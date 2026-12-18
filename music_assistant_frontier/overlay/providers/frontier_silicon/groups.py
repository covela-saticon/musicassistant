"""Hardware group transactions with state verification, not parallel MA streams."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

from .fsapi import FSError

NONE, CLIENT, SERVER = 0, 1, 2


@dataclass(frozen=True)
class GroupState:
    role: int | None
    group_id: str | None
    name: str | None = None
    attached: int | None = None

    @property
    def known(self) -> bool:
        return self.role == NONE or (
            self.role in (CLIENT, SERVER) and bool(self.group_id)
        )


async def read_group(api) -> GroupState:
    role = await api.get("multiroom.group.state")
    if type(role) is not int or role not in (NONE, CLIENT, SERVER):
        return GroupState(None, None)
    if role == NONE:
        return GroupState(NONE, None)
    group_id = await api.get("multiroom.group.id")
    if not isinstance(group_id, str) or not group_id.strip():
        return GroupState(None, None)
    name = await api.get("multiroom.group.name")
    attached = await api.get("multiroom.group.attachedClients") if role == SERVER else None
    if await api.get("multiroom.group.state") != role or await api.get("multiroom.group.id") != group_id:
        return GroupState(None, None)
    return GroupState(role, group_id, name if isinstance(name, str) else None,
                      attached if type(attached) is int else None)


def same_group(leader: GroupState, child: GroupState) -> bool:
    return bool(leader.role == SERVER and child.role == CLIENT and
                leader.group_id and leader.group_id == child.group_id)


def native_udn(rows: list[dict], ip: str) -> str:
    """Use the peer UDN from the hardware's AudioSync list, not its DMR UUID."""
    values = {row["udn"] for row in rows
              if row.get("ipaddress") == ip and isinstance(row.get("udn"), str)}
    if len(values) != 1:
        raise FSError("Radio is not uniquely identified in the Frontier multiroom device list")
    value = next(iter(values))
    if not re.fullmatch(r"(?:uuid:)?[0-9a-fA-F-]{36}", value):
        raise FSError("Invalid AudioSync device UDN")
    return value.removeprefix("uuid:")


async def wait_group(radio, predicate, *, attempts=10):
    for attempt in range(attempts):
        if attempt:
            await asyncio.sleep(.5)
        await radio.refresh_group()
        if predicate(radio.group):
            return radio.group
    raise FSError("Native group change was not confirmed by the radio")


async def change_members(leader, additions, removals):
    """Apply explicitly requested hardware changes and verify every result."""
    affected = list(dict.fromkeys([leader, *additions, *removals]))
    if set(additions) & set(removals) or leader in additions:
        raise FSError("Select distinct group members")
    for radio in additions + [leader]:
        await radio.ensure_power()
    for radio in affected:
        await radio.refresh_group()
        if not radio.group.known:
            raise FSError("Native group state is unknown")
    if leader in removals:
        if additions or len(removals) != 1:
            raise FSError("Leave the group before creating another")
        if leader.group.role != NONE:
            await leader.api.set("multiroom.group.state", 0)
            await wait_group(leader, lambda g: g.role == NONE)
        return
    if leader.group.role == CLIENT:
        raise FSError("Use the existing native group leader")
    for radio in additions:
        if radio.group.role != NONE and not same_group(leader.group, radio.group):
            raise FSError("A selected device already belongs to another native group")
        if radio.group.role == NONE and radio.playback_state_is_active:
            await radio.stop_for_group()
    for radio in removals:
        if radio.group.role != NONE and not same_group(leader.group, radio.group):
            raise FSError("The selected device is not a member of this group")
    pending_add = [r for r in additions if not same_group(leader.group, r.group)]
    pending_remove = [r for r in removals if same_group(leader.group, r.group)]
    if not pending_add and not pending_remove:
        return
    # Resolve all addressed members before the first irreversible change.
    rows = await leader.api.list("multiroom.device.listAll")
    udns = {r: native_udn(rows, r.api.ip) for r in pending_add + pending_remove}
    created_id = None
    try:
        if pending_add and leader.group.role == NONE:
            name = ("MA " + leader.radio_name)[:32]
            await leader.api.set("multiroom.group.create", name)
            group = await wait_group(leader, lambda g: g.role == SERVER and bool(g.group_id))
            created_id = group.group_id
        for radio in pending_remove:
            await leader.api.set("multiroom.group.removeClient", udns[radio])
            await wait_group(radio, lambda g: g.role == NONE)
        for radio in pending_add:
            await leader.api.set("multiroom.group.addClient", udns[radio])
            await wait_group(radio, lambda g: same_group(leader.group, g))
        await leader.refresh_group()
        if pending_remove and not pending_add and leader.group.role == SERVER and leader.group.attached == 0:
            await leader.api.set("multiroom.group.destroy", 1)
            await wait_group(leader, lambda g: g.role == NONE)
    except Exception:
        # Never destroy somebody else's existing group. A newly created group
        # can only be rolled back if its identity is still confirmed.
        if created_id is not None:
            try:
                await leader.refresh_group()
                if leader.group.role == SERVER and leader.group.group_id == created_id:
                    await leader.api.set("multiroom.group.destroy", 1)
            except FSError:
                leader.logger.warning("Could not roll back newly created Frontier group")
        raise
