"""Select a usable Windows filename for a downloaded Telegram attachment."""

from datetime import datetime
import mimetypes
import ntpath
import re
import unicodedata


_EXTENSION = re.compile(r"\.[A-Za-z0-9][A-Za-z0-9_+-]{0,19}$")
_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_GENERIC_MIME = frozenset(("application/octet-stream", "application/unknown"))
_TYPICAL_EXTENSION = {"messagePhoto": ".jpg", "messageVideo": ".mp4", "messageVideoNote": ".mp4",
                      "messageAnimation": ".mp4", "messageVoiceNote": ".oga"}


#: What Windows runs, installs, mounts or lets change its settings when it is opened.
#: NVDA asks about its add-ons itself.
_RUNNABLE = frozenset("""
    a3x ade adp ahk appinstaller application appref-ms appx appxbundle asp au3 bas bat cer chm cmd com cpl crt csh der
    diagcab diagcfg diagpkg dll docm dotm exe gadget hlp hta img inf ins iqy iso isp jar jnlp job js jse ksh library-ms
    lnk mcf mda mdb mde mdw mdz mjs msc msh msh1 msh2 mshxml msi msix msixbundle msp mst msu ocx osd oxt
    p12 pfx pif pl potm ppam ppsm pptm ps1 ps1xml ps2 ps2xml psc1 psc2 psd1 psm1 py pyc pyo pyw pyz pyzw rb rdp reg
    scf scr sct search-ms searchconnector-ms settingcontent-ms sh shb shs sldm slk sys theme themepack udf url vb vbe
    vbp vbs vhd vhdx vsmacros website wim ws wsb wsc wsf wsh xbap xla xlam xll xlsb xlsm xltm xnk
""".split())


def plain_name(name):
    """The name of a file as it really reads: without characters that cannot be
    seen or that turn the order of the others, and without long runs of spaces."""
    visible = (" " if char.isspace() else char for char in ntpath.basename(name)
               if char.isspace() or unicodedata.category(char) not in ("Cc", "Cf"))
    return " ".join("".join(visible).split()).rstrip(". ")  # Which Windows drops too.


def runnable_type(name):
    """The extension of a file that can run a program, or ""."""
    _, dot, extension = plain_name(name).casefold().rpartition(".")
    return extension if dot and extension in _RUNNABLE else ""


def _extension(name):
    suffix = ntpath.splitext(name)[1]
    return suffix if _EXTENSION.fullmatch(suffix) else ""


def _unnamed_attachment(message, prefix):
    timestamp = ""
    if message.date > 0:
        try:
            timestamp = datetime.fromtimestamp(message.date).strftime("%Y-%m-%d_%H-%M-%S")
        except (OSError, OverflowError, ValueError):
            pass
    return "_".join(filter(None, (prefix, timestamp, str(message.file_id or message.message_id))))


def attachment_filename(message, downloaded, fallback):
    name = _INVALID_NAME.sub("_", ntpath.basename(message.media_name)).strip().rstrip(". ")
    suffix = _extension(name)
    if not suffix:
        content_type = message.mime_type.partition(";")[0].strip().lower()
        inferred = (mimetypes.guess_extension(content_type, strict=False)
                    if content_type and content_type not in _GENERIC_MIME else "")
        inferred = inferred if inferred and _EXTENSION.fullmatch(inferred) else ""
        cached = _extension(ntpath.basename(downloaded))
        suffix = cached if cached.lower() not in ("", ".bin", ".tmp") else (
            inferred or _TYPICAL_EXTENSION.get(message.kind, ""))
        name = (name or _unnamed_attachment(message, fallback)) + suffix
    if ntpath.isreserved(name):
        name = "_" + name
    return name


def attachment_wildcard(filename, all_files):
    suffix = _extension(filename)
    all_files_filter = f"{all_files} (*.*)|*.*"
    if suffix:
        return f"{suffix[1:].upper()} (*{suffix})|*{suffix}|{all_files_filter}"
    return all_files_filter
