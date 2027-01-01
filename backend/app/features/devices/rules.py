"""Shared rules for tools that act on other machines (SSH servers, Android devices over adb).

Three ideas, in one place so ssh and adb can't drift apart:
  * a destructive-command guard that holds in EVERY mode, yolo included (the owner can always run those themselves);
  * a transfers folder: the only local place file tools read from or write to, so "upload a file" can never mean "upload ~/.ssh/id_*";
  * output trimming.
"""

import re
from pathlib import Path

from app.foundation.config import settings

OUT_LIMIT = 7000

# Things that destroy a whole machine or disk. Matched on the command text the model wrote.
_ROOTS = r"(?:/|/\*|~|~/|\$HOME|\"\$HOME\"|\$\{HOME\}|~/Desktop|\$HOME/Desktop|/home/[^/\s]+(?:/Desktop)?|/home|/etc|/usr|/var|/boot|/root|/bin|/lib|/opt|/srv|/mnt|/media|/data|/system|/sdcard|/storage)/?\*?"
CATASTROPHIC = (
    (
        re.compile(rf"\brm\s+(?:-[a-zA-Z-]*\s+)*-[a-zA-Z]*[rR][a-zA-Z]*\s+(?:-[a-zA-Z-]+\s+)*{_ROOTS}(?=\s|;|&|\||$)"),
        "recursive delete of a top-level directory",
    ),
    (re.compile(r"--no-preserve-root"), "rm --no-preserve-root"),
    (re.compile(rf"\bfind\s+{_ROOTS}\s.*-delete\b"), "deleting everything a find over a top-level directory matches"),
    (re.compile(r"\bmkfs(?:\.\w+)?\b"), "creating a filesystem (wipes a disk)"),
    (re.compile(r"\bwipefs\b|\bshred\b[^|;&]*\s/dev/|\bblkdiscard\b"), "wiping a disk"),
    (re.compile(r"\bdd\b[^|;&]*\bof=/dev/(?:sd|nvme|vd|hd|xvd|mmcblk|block|disk)"), "writing straight to a disk"),
    (re.compile(r">\s*/dev/(?:sd|nvme|vd|hd|xvd|mmcblk)"), "redirecting into a disk device"),
    (re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "a fork bomb"),
    (re.compile(r"\bcryptsetup\s+(?:luksFormat|erase|luksErase)\b"), "erasing an encrypted volume"),
    (
        re.compile(r"\bchmod\s+-R\s+[0-7]*7[0-7]*\s+/\s*$|\bchown\s+-R\s+\S+\s+/\s*$"),
        "changing permissions or owner of the whole filesystem",
    ),
    (re.compile(r"recovery\s+--wipe_data|MASTER_CLEAR|\bwipe\s+data\b|factory[_ ]?reset", re.I), "a factory reset"),
)


# Hypervisor control. libvirt group membership is root-equivalent, so the agent gets no direct VM control.
# This is a speed bump for a model that reaches for the obvious command, not a sandbox: text matching cannot stop `v=vir; ${v}sh`.
HYPERVISOR = re.compile(
    r"\b(?:virsh|virt-(?:manager|viewer|install|clone|customize|edit|builder|sysprep|v2v|top|df|ls|cat|copy-in|copy-out)|guest(?:fish|mount|unmount)|"
    r"qemu-(?:img|system-\S+|nbd|io)|libvirtd?)\b|/var/lib/libvirt|/run/libvirt|libvirt-sock|qemu:///",
    re.I,
)


def hypervisor_reason(command: str) -> str | None:
    if HYPERVISOR.search(command):
        return (
            "Refused: direct libvirt/qemu access is root-equivalent and is not available to the agent. "
            "Reach a VM over SSH (ssh_run) instead."
        )
    return None


def refuse_reason(command: str) -> str | None:
    """Why this command may not run at all (even in yolo), or None."""
    for pattern, why in CATASTROPHIC:
        if pattern.search(command):
            return f"Refused: {why}. This is blocked in every mode; if you really mean it, the owner has to run it themselves."
    return None


def trim(text: str, limit: int = OUT_LIMIT) -> str:
    text = text.strip("\n")
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    return text[:head] + f"\n[… {len(text) - limit:,} characters cut …]\n" + text[-(limit - head) :]


def transfers() -> Path:
    path = Path(settings.transfers_dir)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def local_file(name: str, *, must_exist: bool) -> Path:
    """A path inside the transfers folder, from a plain relative name. Anything that escapes it is refused."""
    name = (name or "").strip()
    if not name or name.startswith(("/", "~")) or ".." in Path(name).parts or "\x00" in name:
        raise ValueError("Use a plain file name inside the transfers folder (no absolute paths, no ..).")
    root = transfers().resolve()
    path = (root / name).resolve()
    if root != path and root not in path.parents:
        raise ValueError("That path leaves the transfers folder.")
    if must_exist and not path.exists():
        raise ValueError(f"{name} is not in the transfers folder ({root}). Put it there first.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
