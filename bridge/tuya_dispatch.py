# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from .tuya_cloud import TuyaCloudController
from .tuya_local import TuyaLocalController


class TuyaController:
    def __init__(self, local: TuyaLocalController, cloud: TuyaCloudController):
        self.local = local
        self.cloud = cloud
        self.on_timer_cancel: Callable[[str], None] | None = None
        self._timer_gen: dict[str, int] = {}

    @property
    def devices_cfg(self) -> dict:
        merged = dict(self.cloud.devices_cfg)
        merged.update(self.local.devices_cfg)
        return merged

    def _resolve(self, device_name: str) -> TuyaLocalController | TuyaCloudController:
        if device_name in self.local.devices_cfg:
            return self.local
        if device_name in self.cloud.devices_cfg:
            return self.cloud
        raise KeyError(f"Nieznane urządzenie Tuya: '{device_name}'")

    def cancel_pending_off(self, device_name: str) -> None:
        if self.on_timer_cancel:
            self.on_timer_cancel(device_name)
        self._timer_gen[device_name] = self._timer_gen.get(device_name, 0) + 1

    async def turn_on(
        self, device_name: str, dimmer_level_percent: int | None = None, reason: str | None = None,
    ) -> None:
        self.cancel_pending_off(device_name)
        await self._resolve(device_name).turn_on(device_name, dimmer_level_percent, reason=reason)

    async def turn_off(self, device_name: str, reason: str | None = None) -> None:
        self.cancel_pending_off(device_name)
        await self._resolve(device_name).turn_off(device_name, reason=reason)

    async def finish_restored_timer(self, device_name: str) -> None:
        # Zakończenie własnego odliczania nie jest ręczną zmianą stanu.
        await self._resolve(device_name).turn_off(device_name, reason="wznowienie odliczania")

    async def toggle(self, device_name: str, reason: str | None = None) -> None:
        self.cancel_pending_off(device_name)
        await self._resolve(device_name).toggle(device_name, reason=reason)

    async def set_dp(self, device_name: str, dp_code: str, value: object, reason: str | None = None) -> None:
        await self._resolve(device_name).set_dp(device_name, dp_code, value, reason=reason)

    async def get_status(self, device_name: str) -> dict:
        return await self._resolve(device_name).get_status(device_name)

    async def get_all_statuses(self) -> dict[str, dict | None]:
        local_result, cloud_result = await asyncio.gather(
            self.local.get_all_statuses(), self.cloud.get_all_statuses(),
        )
        return {**cloud_result, **local_result}

    async def turn_on_for_duration(
        self, device_name: str, duration_seconds: int, dimmer_level_percent: int | None = None,
        reason: str | None = None, on_state_change: Callable[[bool], Awaitable[None]] | None = None,
    ) -> None:
        self.cancel_pending_off(device_name)
        generation = self._timer_gen[device_name]
        async def current_state(is_on: bool) -> None:
            if on_state_change and self._timer_gen.get(device_name) == generation:
                await on_state_change(is_on)

        await self._resolve(device_name).turn_on_for_duration(
            device_name, duration_seconds, dimmer_level_percent, reason=reason, on_state_change=current_state if on_state_change else None,
            still_valid=lambda: self._timer_gen.get(device_name) == generation,
        )
