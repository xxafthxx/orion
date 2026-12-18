"""Read-only phone connection guidance; never returns pairing codes or access keys."""
import shutil
from pathlib import Path

from . import Ctx, tool
from .. import security


@tool("mobile_connection", "Check phone access and explain how to connect to ORION Mobile securely. "
      "Use for 'How do I connect my phone to ORION?', 'Is mobile access ready?', or 'phone connection status'. "
      "Reports setup requirements, not an assertion of network reachability.", {}, [], label="phone connection")
def mobile_connection(ctx: Ctx) -> dict:
    installed = bool(shutil.which("tailscale") or Path(r"C:\Program Files\Tailscale\tailscale.exe").is_file())
    hostname = security.remote_host()
    return {
        "tailscale_installed": installed,
        "trusted_hostname_configured": bool(hostname),
        "mobile_url": f"https://{hostname}/mobile" if hostname else "Not configured yet",
        "dashboard_url": f"https://{hostname}/" if hostname else "Not configured yet",
        "connection_verified": False,
        "next_steps": ("Install Tailscale on the PC and Android phone; sign into the same account. "
                       "Set mobile.hostname in config.yaml to the exact PC HTTPS hostname from Tailscale. "
                       f"Use tailscale serve --bg http://{security.expected_host()} and tailscale serve status. "
                       "ORION must reload its configuration before remote access works. "
                       "Open Mobile from the authenticated desktop dashboard to generate a one-time code, "
                       "then open the private HTTPS root address on the phone and pair it. "
                       "The normal dashboard works on phones; /mobile remains an optional compact view. "
                       "Tap Approve once when prompted to run a remote instruction."),
        "available": "Responsive full dashboard with 3D core, all status panels, shared chat, image attachments, "
                     "live task activity, pause/resume/cancel controls, microphone transcription with review.",
        "limits": "PC must stay awake. Desktop streaming, code-diff review, general file uploads and push notifications "
                  "are not implemented in this first stage. No public router ports or Tailscale Funnel needed.",
    }


SELFTEST = [("mobile_connection", {})]
