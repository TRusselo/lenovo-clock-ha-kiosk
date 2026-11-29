"""Lenovo Clock Touch, a Kiosk Satellite plugin: taps, slams, shakes and positions read from the clock's
accelerometer, as Kiosk Satellite gesture triggers, and screen rotation when the clock is stood on a side.

Installed from its GitHub repository through Kiosk Satellite's own repository install (previewPluginRepository,
then installPluginRepository), signed in the same way as Casting Helper (lck/plugin.py). Kiosk Satellite takes
the repository's latest release itself and checks it against its published SHA-256. A repository install is
also the only kind Kiosk Satellite checks for updates (lib/managers/plugins/plugin_manager.dart), so the clock
offers each new release later. Nothing is downloaded on the computer.

The plugin's root helper runs su from Kiosk Satellite, so Kiosk Satellite is allowed in Magisk first: a row in
Magisk's policies table for its uid (policy 2 = allow, until 0 = for good), the same row Magisk's Superuser tab
writes. Without it, taps work but the sensitivity, screen-touch filter, motion gestures and rotation don't.

A failure here never stops setup: the tool says so in one line, with the install link.
"""
from __future__ import annotations

import logging
import re

from lck import clock
from lck.kiosk import PKG
from lck.plugin import _Api, _secret, _why
from lck.steps import Step

REPO = "https://github.com/TRusselo/lenovo-clock-touch"
ID = "lenovo-clock-touch"
NAME = "Lenovo Clock Touch"
LINK = "https://kiosksatellite.com/redirect/plugin/?repository=TRusselo/lenovo-clock-touch"
ALLOW = 2

log = logging.getLogger("lck")


def ks_uid(ctx) -> int | None:
    """Kiosk Satellite's Android uid, from the owner of its data folder."""
    out = clock.su(ctx, f"stat -c %u /data/data/{PKG}", check=False, timeout=30).strip()
    return int(out) if re.fullmatch(r"\d{5,}", out) else None


def _policy(ctx, uid: int) -> str:
    return clock.su(ctx, f'magisk --sqlite "SELECT policy FROM policies WHERE uid={uid}"', check=False,
                    timeout=30)


def root_allowed(ctx, uid: int) -> bool:
    return f"policy={ALLOW}" in _policy(ctx, uid)


def allow_root(ctx) -> bool:
    """Allow Kiosk Satellite in Magisk, for good. True once Magisk's database says so."""
    uid = ks_uid(ctx)
    if uid is None:
        log.info("%s: Kiosk Satellite's uid not found", NAME)
        return False
    if root_allowed(ctx, uid):
        return True
    clock.su(ctx, "magisk --sqlite \"INSERT OR REPLACE INTO policies (uid,policy,until,logging,notification) "
                  f"VALUES({uid},{ALLOW},0,1,1)\"", check=False, timeout=30)
    return root_allowed(ctx, uid)


class TouchStep(Step):
    name = "clock-touch"
    title = "Add Lenovo Clock Touch to Kiosk Satellite"
    recover = staticmethod(clock.recover_if_lost)   # lost the clock: wait, then start again

    def run(self, ctx) -> None:
        try:
            clock.require_clock(ctx)
            rooted = allow_root(ctx)
            secret = _secret(ctx)
            if not secret:
                raise RuntimeError("Kiosk Satellite's remote admin isn't set up")
            api = _Api(ctx, secret)
            mine = [p for p in api("listPlugins") or [] if p.get("id") == ID]
            if mine and mine[0].get("enabled"):
                version = mine[0].get("version", "")
                ctx.ui.say(f"{NAME} {version} is already in Kiosk Satellite, and on.")
                self._root_note(ctx, rooted)
                return
            with ctx.ui.busy(f"Adding {NAME} to Kiosk Satellite, from its newest release"):
                api("setPluginsEnabled", {"enabled": True})
                if not mine:
                    preview = api("previewPluginRepository", {"url": REPO}) or {}
                    if (preview.get("manifest") or {}).get("id") != ID or not preview.get("previewId"):
                        raise RuntimeError("its repository didn't offer the plugin")
                    api("installPluginRepository", {"previewId": preview["previewId"], "trusted": True})
                    version = preview["manifest"].get("version", "")
                else:
                    version = mine[0].get("version", "")
                api("enablePlugin", {"id": ID})
        except Exception as e:
            log.info("%s: install failed (%s: %s)", NAME, type(e).__name__, e)
            ctx.ui.say(f"{NAME} wasn't added ({_why(e)}). Setup goes on without it. To add it yourself, open "
                       f"this link and choose Trust and install: {LINK}")
            return
        ctx.ui.ok(f"{NAME} {version} is in Kiosk Satellite, and on. Give its taps and motions actions in Kiosk "
                  "Satellite: Settings, Gestures, Add Gesture, Plugin Trigger. Kiosk Satellite offers its "
                  "updates.")
        self._root_note(ctx, rooted)

    @staticmethod
    def _root_note(ctx, rooted: bool) -> None:
        if not rooted:
            ctx.ui.say(f"Kiosk Satellite isn't allowed root in Magisk, so {NAME} has taps only. To allow it: "
                       "Magisk, Superuser, + (add), Kiosk Satellite.")
