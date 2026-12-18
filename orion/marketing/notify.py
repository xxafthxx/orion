"""Desktop notifications (Windows toast via PowerShell, no extra packages) + dashboard inbox."""
from __future__ import annotations

import logging
import subprocess
import sys
from xml.sax.saxutils import escape

from . import db

log = logging.getLogger(__name__)

APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
<toast activationType="protocol" launch="{url}"><visual><binding template="ToastGeneric"><text>{title}</text><text>{body}</text></binding></visual></toast>
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def notify(title: str, message: str, post_id: int | None = None, url: str = "") -> None:
    """Always records the notification; also shows a Windows toast when possible."""
    db.add_notification(title, message, post_id)
    log.warning("NOTIFY: %s - %s", title, message)
    if sys.platform != "win32":
        return
    script = PS.replace("{title}", escape(title[:120])).replace("{body}", escape(message[:300])) \
        .replace("{url}", escape(url, {'"': "&quot;"})).replace("{app}", APP_ID)
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       timeout=20, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # noqa: BLE001
        log.warning("Toast failed: %s", e)
