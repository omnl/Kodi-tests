"""Apply Tacto's touch and kiosk integration to the pinned Kodi Omega skin tree."""
from pathlib import Path
from xml.etree import ElementTree as ET


KIOSK = "Skin.HasSetting(kioskmode)"
NORMAL = "!" + KIOSK
PLAYER = "RunScript(script.tacto,player)"
VIDEO = "!VideoPlayer.Content(livetv) + !VideoPlayer.HasMenu + !Player.IsRemote"
HEADER = "TactoHeaderActions"

# These windows change the installation, library sources or profile. Browsing,
# Info, Play, playback options and the library's native views remain available.
ADMIN_WINDOWS = {
    "Settings", "SettingsCategory", "SkinSettings", "SettingsProfile", "SettingsScreenCalibration",
    "FileManager", "SmartPlaylistEditor", "SmartPlaylistRule", "MyMusicPlaylistEditor",
    "DialogMediaSource", "DialogAddonSettings", "DialogGameControllers", "DialogVideoManager",
    "DialogPVRChannelManager", "DialogPVRGroupManager", "DialogContextMenu",
}


def require(element, path):
    target = element.find(path)
    if target is None:
        raise ValueError(f"Expected Estuary element {path}")
    return target


def add(element, tag, text, **attributes):
    ET.SubElement(element, tag, attributes).text = text


def patch_includes(root):
    root.insert(0, ET.Element("include", file="TactoTouch.xml"))
    bar = require(root, "include[@name='TopBar']/definition")
    # Keep the clock and the now-playing group clear of the added touch buttons.
    clock = next(group for group in bar.findall(".//control[@type='grouplist']")
                 if group.findtext("right") == "20" and group.findtext("width") == "900")
    for guard, offset in ((KIOSK, 96), ("$EXP[TactoVideoInfo]", 96)):
        add(clock, "animation", "Conditional", effect="slide", end=f"-{offset},0", time="0", condition=guard)
    add(bar, "include", HEADER)


def patch_settings(root):
    general = require(root, ".//control[@id='700']")
    position = list(general).index(require(general, "control[@id='701']"))
    switch = ET.fromstring("""
        <control type="radiobutton" id="19200">
            <include>DefaultSettingButton</include>
            <label>$LOCALIZE[31990]</label>
            <selected>Skin.HasSetting(kioskmode)</selected>
            <onclick condition="!Skin.HasSetting(kioskmode)">RunScript(script.tacto,kiosk-enable)</onclick>
        </control>""")
    general.insert(position, switch)


def patch_video_osd(root):
    menu = require(root, ".//control[@id='201']")
    button = ET.SubElement(menu, "control", type="radiobutton", id="19202")
    icon = ET.SubElement(button, "include", content="OSDButton")
    ET.SubElement(icon, "param", name="texture", value="icons/now-playing/fullscreen.png")
    add(button, "label", "$LOCALIZE[31992]")
    add(button, "onclick", "Dialog.Close(videoosd)")
    add(button, "onclick", PLAYER)
    add(button, "visible", VIDEO)


def protect_library_controls(root):
    for control in root.iter("control"):
        actions = [action.text or "" for action in control.findall("onclick")]
        if any(action.startswith(("InstallAddon(", "Addon.OpenSettings(", "UpdateLibrary(",
                                  "EnableAddon(", "RunScript(plugin.library.node.editor"))
               for action in actions):
            add(control, "visible", NORMAL)


def customize_skin(directory: Path):
    """Called on a new, complete upstream tree, after copying the Tacto overlay."""
    for path in sorted((directory / "xml").glob("*.xml")):
        source = path.read_text(encoding="utf-8")
        # Invert the upstream opt-in so a new profile immediately has touch
        # back buttons, widget scrollbars and the wider navigation controls.
        text = source.replace("!Skin.HasSetting(touchmode)", "Skin.HasSetting(tacto_hide_touch_controls)")
        text = text.replace("Skin.HasSetting(touchmode)", "!Skin.HasSetting(tacto_hide_touch_controls)")
        text = text.replace("Skin.ToggleSetting(touchmode)", "Skin.ToggleSetting(tacto_hide_touch_controls)")
        name = path.stem
        if name == "Includes_DialogSelect":
            text = text.replace("<font>font16</font>", "<font>font14</font>")
        root = ET.fromstring(text, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        if name == "Includes":
            patch_includes(root)
        elif name == "SkinSettings":
            patch_settings(root)
        elif name == "Home":
            # The distribution snapshot includes a Debian-only image. Kodi
            # supplies the actual vendor logo separately on each platform.
            for parent in root.iter("control"):
                for image in parent.findall("control[@type='image']"):
                    if image.findtext("texture") == "from-debian-logo.png":
                        parent.remove(image)
            for include in root.findall(".//include[@content='IconButton']"):
                action = include.find("param[@name='onclick']")
                if action is not None and action.get("value") == "ActivateWindow(settings)":
                    ET.SubElement(include, "param", name="visible", value=NORMAL)
        elif name == "VideoFullScreen":
            add(root, "onload", PLAYER, condition=VIDEO + " + !String.IsEqual(Window(Home).Property(Tacto.TouchHandoff),true)")
            add(root, "onunload", "ClearProperty(Tacto.TouchHandoff,home)")
        elif name == "VideoOSD":
            patch_video_osd(root)
        elif name == "DialogVideoInfo":
            for include in root.findall(".//include[@content='InfoDialogButton']"):
                item = include.find("param[@name='id']")
                if item is not None and item.get("value") in {"6", "10"}:
                    visible = require(include, "param[@name='visible']")
                    visible.set("value", f"[{visible.get('value')}] + {NORMAL}")
            add(require(root, ".//control[@id='400']"), "visible", NORMAL)
        if name in {"DialogVideoInfo", "DialogMusicInfo", "DialogPictureInfo", "DialogPVRInfo"}:
            add(require(root, "controls"), "include", HEADER)
        if name in ADMIN_WINDOWS:
            action = "Action(Back)" if name.startswith("Dialog") else "ReplaceWindow(home)"
            add(root, "onload", action, condition=KIOSK)
        if name.startswith("My"):
            protect_library_controls(root)
        # Keep untouched files byte-for-byte identical to upstream.
        original = ET.fromstring(source, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        if ET.tostring(root) != ET.tostring(original):
            path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n")

    strings = {
        31990: ("Kiosk mode", "Kiosk-Modus"),
        31991: ("Unlock kiosk", "Kiosk entsperren"),
        31992: ("Touch player", "Touch-Player"),
    }
    for language in ("en_gb", "de_de"):
        po = directory / "language" / f"resource.language.{language}" / "strings.po"
        with po.open("a", encoding="utf-8") as out:
            for number, (english, german) in strings.items():
                translation = german if language == "de_de" else ""
                out.write(f'\nmsgctxt "#{number}"\nmsgid "{english}"\nmsgstr "{translation}"\n')
