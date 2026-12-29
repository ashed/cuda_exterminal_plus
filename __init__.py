"""ExTerminal plugin for CudaText."""
# pylint: disable=wildcard-import,unused-wildcard-import,relative-beyond-top-level,invalid-name,global-statement,too-many-instance-attributes,too-many-public-methods,too-many-locals,too-many-branches,too-many-statements,too-many-return-statements,broad-exception-caught,consider-using-f-string,import-outside-toplevel,missing-function-docstring,missing-class-docstring,line-too-long,unused-argument,too-many-arguments,too-many-lines

import os
import sys
import json
import shlex
import time
from cudatext import *
import cudatext_cmd as cmds

from cudax_lib import get_translation,get_opt
_ = get_translation(__file__)  # I18N

MIN_WINDOWS_VER = '6.1.7601'  # Windows 7 build 7601
os_ok = True
if os.name=='nt':
    import platform
    def versiontuple(v):
        return tuple(map(int, (v.split(".")))) if v and '.' in v else (0,0,0)
    version_need = versiontuple(MIN_WINDOWS_VER)
    version_our = versiontuple(platform.version())

    if version_our < version_need:
        msg_box(_('ExTerminal does not support Windows older than 7'), MB_OK+MB_ICONERROR)
        os_ok = False

if os_ok:
    from .terminal import Terminal
else:
    Terminal = None


TERMINALS_LIMIT = 4
EXTERNAL_POLL_INTERVAL = 500  # ms; watch external GUI terminal exit
EXTERNAL_LAUNCH_DEBOUNCE = 1.0  # seconds; one window per activation

SHELL_UNIX = 'bash'
SHELL_MAC = 'bash'
SHELL_WIN = 'cmd.exe'

# Available shells per OS (json config)
SHELLS_UNIX_CHOICES = ['bash', 'fish', 'zsh', 'kitty', 'zutty']
SHELLS_WIN_CHOICES = ['cmd.exe', 'powershell']

CODEPAGES_WIN = ['auto', '850', '866', '65001']
CODEPAGE_AUTO = 'auto'

IS_WIN = os.name=='nt'
IS_MAC = sys.platform=='darwin'

opt_colors = False
opt_esc_focuses_editor = False
opt_show_caption = False
opt_themed = False
opt_ctrl_c = False
opt_ctrl_x = False
opt_ctrl_v = False
opt_color = False

def str_to_bool(s):
    """Accept '1', '0', 'true', 'false' (case-insensitive)."""
    if s is None:
        return False
    return str(s).lower() in ('1', 'true')

def bool_to_str(v):
    return 'true' if v else 'false'


fn_icon = os.path.join(os.path.dirname(__file__), 'ex_terminal.png')
fn_icon_active = os.path.join(os.path.dirname(__file__), 'ex_terminal_active.png')
if not os.path.isfile(fn_icon_active):
    fn_icon_active = fn_icon
# "Started" icon (terminal 0): red-outlined contrasted mark with chevron badge.
fn_icon_start = os.path.join(os.path.dirname(__file__), 'icons', 'ex_terminal_0.png')
if not os.path.isfile(fn_icon_start):
    fn_icon_start = fn_icon

# CudaText sets bottom-panel button images by imagelist index (PROC_BOTTOMPANEL_SET_PROP).
# Adding the same file to the shared imagelist on every refresh changes indexes and
# can make unrelated sidebar/bottom-panel buttons show the wrong icon. Cache one
# index per icon path and reuse it for all later redraws.
_bottompanel_imagelist = None
_bottompanel_icon_indices = {}

def _bottompanel_icon_index(icon_path):
    # Return a stable imagelist index for icon_path, or -1 if it cannot be added.
    global _bottompanel_imagelist
    if not icon_path:
        return -1
    key = os.path.abspath(icon_path)
    if not os.path.isfile(key):
        return -1
    if key in _bottompanel_icon_indices:
        return _bottompanel_icon_indices[key]
    if _bottompanel_imagelist is None:
        _bottompanel_imagelist = app_proc(PROC_SIDEPANEL_GET_IMAGELIST, '')
    idx = imagelist_proc(_bottompanel_imagelist, IMAGELIST_ADD, key)
    if isinstance(idx, int) and idx >= 0:
        _bottompanel_icon_indices[key] = idx
        if DEBUG:
            _log('cached bottompanel icon path={} index={}'.format(os.path.basename(key), idx))
        return idx
    return -1

def _terminal_number(name):
    # 'ExTerminal 12' -> 12
    return int(str(name).rsplit(' ', 1)[-1])

def _icons_dir_for(base_path):
    # Generated/numbered icons live in <plugin>/icons.
    base_dir = os.path.dirname(base_path) or os.path.dirname(__file__)
    return os.path.join(base_dir, 'icons')


def _numbered_icon_path(base_path, number, active=False):
    """Canonical numbered icon path.

    Naming is unified:
      inactive: ex_terminal_N.png
      active:   ex_terminal_active_N.png

    Generated icons are stored in cuda_exterminal/icons/.
    """
    _root, ext = os.path.splitext(base_path)
    name = 'ex_terminal_active_{}{}'.format(number, ext) if active else 'ex_terminal_{}{}'.format(number, ext)
    return os.path.join(_icons_dir_for(base_path), name)

# DEBUG MODE: Set DEBUG = 1 to enable console output logging
DEBUG = 0

def _log(s):
    # Log message to CudaText console/output if DEBUG is enabled
    if not DEBUG:
        return
    msg_status('[ExTerminal] ' + str(s))

def _draw_terminal_badge(img, text, active=False, chevron=False, red_outline=False):
    """Draw a unified badge on terminal icon image (RGBA)."""
    from PIL import ImageDraw, ImageFont
    img = img.convert('RGBA')
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font = None
    font_size = max(8, int(h * 0.56)) if (len(str(text)) <= 1 and not chevron) else max(8, int(h * 0.52))
    for fp in [
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/TTF/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
    ]:
        if os.path.isfile(fp):
            font = ImageFont.truetype(fp, font_size)
            break
    if font is None:
        font = ImageFont.load_default()
    txt = str(text)
    bb = draw.textbbox((0, 0), txt, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    tx_off, ty_off = bb[0], bb[1]
    pad_x = 2
    pad_y = 1
    bx1 = w - 1
    by1 = h - 1
    bx0 = max(0, bx1 - tw - pad_x * 2)
    by0 = max(0, by1 - th - pad_y * 2)
    # Badge colors.
    if chevron:
        bg = (180, 30, 30, 245) if not active else (220, 60, 30, 245)
    else:
        bg = (220, 90, 30, 240) if active else (45, 45, 45, 235)
    outline = (255, 80, 80, 255) if (red_outline or chevron) else (255, 255, 255, 230)
    draw.rectangle([bx0, by0, bx1, by1], fill=bg, outline=outline)
    draw.text((bx0 + pad_x - tx_off, by0 + pad_y - ty_off), txt, fill=(255, 255, 255, 255), font=font)
    if red_outline:
        # Contrasting red frame around the whole icon (started/terminal 0 mark).
        draw.rectangle([0, 0, w - 1, h - 1], outline=(255, 40, 40, 255))
        draw.rectangle([1, 1, w - 2, h - 2], outline=(255, 40, 40, 170))
    return img


def _ensure_numbered_icon(base_path, number, active=False):
    """Return icon path for a terminal number/state.

    Unified naming (canonical):
      inactive: ex_terminal_N.png
      active:   ex_terminal_active_N.png

    Terminal 0 is not a numbered terminal. It is the permanent "start" button
    and always uses fn_icon_start (red outline + chevron badge). It must never
    be re-enumerated as ex_terminal_0.png / ex_terminal_active_0.png here.

    Generated icons are stored in cuda_exterminal/icons/.
    Legacy names/locations are accepted for backward compatibility, but new
    generated files always use canonical names in icons/.
    """
    if number is None:
        return base_path
    n = int(number)
    if n <= 0:
        # Never enumerate the start icon as a terminal badge.
        return fn_icon_start

    base_dir = os.path.dirname(base_path) or os.path.dirname(__file__)
    icons_dir = _icons_dir_for(base_path)
    _root_unused, ext = os.path.splitext(base_path)
    name_inactive = 'ex_terminal_{}{}'.format(number, ext)
    name_active = 'ex_terminal_active_{}{}'.format(number, ext)
    name_hilite = 'ex_terminal_hilite_{}{}'.format(number, ext)

    # Canonical locations (icons/ preferred, then plugin root for manual files).
    pre_inactive = [os.path.join(icons_dir, name_inactive), os.path.join(base_dir, name_inactive)]
    pre_active = [os.path.join(icons_dir, name_active), os.path.join(base_dir, name_active)]
    pre_hilite = [os.path.join(icons_dir, name_hilite), os.path.join(base_dir, name_hilite)]

    # Legacy names produced by older versions.
    legacy_inactive = [
        os.path.join(icons_dir, 'ex_terminal_n{}{}'.format(number, ext)),
        os.path.join(base_dir, 'ex_terminal_n{}{}'.format(number, ext)),
        os.path.join(base_dir, 'ex_terminal_n{}{}'.format(number, ext)),
    ]
    legacy_active = [
        os.path.join(icons_dir, 'ex_terminal_active_n{}{}'.format(number, ext)),
        os.path.join(base_dir, 'ex_terminal_active_n{}{}'.format(number, ext)),
    ]
    bad_active = [
        os.path.join(icons_dir, 'ex_terminal_active_active_n{}{}'.format(number, ext)),
        os.path.join(base_dir, 'ex_terminal_active_active_n{}{}'.format(number, ext)),
    ]

    if DEBUG:
        _log('icon-select n={} active={} out={}'.format(
            number, active, os.path.basename(_numbered_icon_path(base_path, number, active=active))))

    # 1) Prefer canonical pre-generated icons, then legacy names.
    candidates = (pre_active + pre_hilite + legacy_active + bad_active) if active else (pre_inactive + legacy_inactive)
    for p in candidates:
        if p and os.path.isfile(p):
            return p

    # 2) Generate canonical numbered icon (PIL fallback) in icons/.
    out = _numbered_icon_path(base_path, number, active=active)
    src = base_path
    # Use the state-specific base icon so active/inactive look matches their base.
    if active and os.path.isfile(fn_icon_active):
        src = fn_icon_active
    elif (not active) and os.path.isfile(fn_icon):
        src = fn_icon
    if not src or not os.path.isfile(src):
        return base_path
    from PIL import Image
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img = Image.open(src).convert('RGBA')
    # Only real terminals (1..N) are drawn here. Terminal 0/start is handled
    # above by fn_icon_start and is never enumerated.
    img = _draw_terminal_badge(img, str(number), active=active, chevron=False, red_outline=False)
    img.save(out)
    if DEBUG:
        _log('icon-generated src={} out={}'.format(os.path.basename(src), os.path.basename(out)))
    return out

# ini = os.path.join(app_path(APP_DIR_SETTINGS), 'plugins.ini')
# section = 'exterminal_plus'
# Legacy INI config; cuda_exterminal_plus uses cuda_exterminal_plus.json config

# Json config file in CudaText user profile directory
json_cfg = os.path.join(app_path(APP_DIR_SETTINGS), 'cuda_exterminal_plus.json')


def _base_name(s):
    return os.path.basename((s or '').strip().strip('"').strip("'")).lower()

def _shell_exe_name(shell):
    """Return executable basename, ignoring arguments in shell command strings."""
    s = (shell or '').strip().strip('"').strip("'")
    if not s:
        return ''
    try:
        parts = shlex.split(s)
    except Exception:
        parts = s.split()
    if not parts:
        return ''
    return os.path.basename(parts[0]).lower()

def is_powershell(shell):
    return _shell_exe_name(shell) in ('powershell', 'powershell.exe')

def is_cmdexe(shell):
    return _shell_exe_name(shell) in ('cmd', 'cmd.exe')

def is_external_terminal(shell):
    # GUI terminal emulators should be launched externally, not embedded via PTY.
    # Check only the executable name so 'zutty -e bash' is still detected.
    return _shell_exe_name(shell) in ('kitty', 'zutty', 'alacritty', 'gnome-terminal', 'xterm', 'konsole')

def normalize_shell(shell, choices, default):
    s = (shell or '').strip()
    if not s:
        return default
    b = _base_name(s)
    for ch in choices:
        if b == ch.lower() or b == (ch.lower() + '.exe'):
            # keep user's form if it already matches choice basename; normalize to choice
            return ch
    # allow explicit full path/custom shell: keep as-is
    return s

def get_windows_console_cp():
    if not IS_WIN:
        return None
    try:
        import ctypes
        cp = ctypes.windll.kernel32.GetConsoleOutputCP()
        cp = int(cp)
        return cp if cp > 0 else None
    except Exception:
        return None

def get_windows_major():
    if not IS_WIN:
        return 0
    try:
        # sys.getwindowsversion(): major 6 = Win7/8/8.1, 10 = Win10/11
        return int(sys.getwindowsversion().major)  # pylint: disable=no-member
    except Exception:
        return 0

def normalize_codepage(value):
    s = str(value or CODEPAGE_AUTO).strip().lower()
    if s in ('auto', ''):
        return CODEPAGE_AUTO
    # accept "cp866", "866"
    if s.startswith('cp'):
        s = s[2:]
    if s in ('850', '866', '65001'):
        return s
    try:
        n = int(s)
        if str(n) in ('850', '866', '65001'):
            return str(n)
    except Exception:
        pass
    return CODEPAGE_AUTO

def resolve_windows_codepage(setting, shell):
    if not IS_WIN:
        return None
    s = normalize_codepage(setting)
    if s != CODEPAGE_AUTO:
        try:
            return int(s)
        except Exception:
            return 65001
    major = get_windows_major()
    detected = get_windows_console_cp()
    if major >= 10:
        # Windows 10/11: better to use UTF-8
        return 65001
    # Windows 7/8
    if is_powershell(shell):
        return 65001
    # cmd.exe (or unknown): prefer detected active OEM code page (e.g. 866 in Russian locale)
    if detected:
        return detected
    return 850

def encoding_for_codepage(cp):
    try:
        n = int(cp)
    except Exception:
        return 'utf-8'
    if n == 65001:
        return 'utf-8'
    # OEM code pages like 850, 866
    return 'cp%d' % n

def shell_basename_display(shell):
    b = _base_name(shell)
    if b == 'powershell.exe':
        return 'powershell'
    return b or shell


class Command:
    def __init__(self):
        self.shell_unix = SHELL_UNIX
        self.shell_mac = SHELL_MAC
        self.shell_win = SHELL_WIN
        self.codepage_win = CODEPAGE_AUTO
        self.shell_str = ''
        self.load_ops()
        self.terminal_id = 0
        self.terminals = []
        self.last_touched = None
        self.h_menu = None
        self._last_icon_state = None
        self._last_external_launch = ('', 0.0)
        self._external_processes = []
        self._external_poll_timer_started = False

    def load_ops(self):
        self.shell_unix = SHELL_UNIX
        self.shell_mac = SHELL_MAC
        self.shell_win = SHELL_WIN
        self.codepage_win = CODEPAGE_AUTO

        global opt_colors
        global opt_esc_focuses_editor
        global opt_show_caption
        global opt_themed
        global opt_ctrl_c
        global opt_ctrl_x
        global opt_ctrl_v
        global opt_color

        # Load json config if it exists (sole config source)
        if os.path.isfile(json_cfg):
            with open(json_cfg, encoding='utf-8') as f:
                j = json.load(f)
            opt_colors   = j.get('colors', opt_colors)
            opt_esc_focuses_editor = j.get('esc_focuses_editor', opt_esc_focuses_editor)
            opt_show_caption = j.get('show_caption', opt_show_caption)
            opt_themed = j.get('themed', opt_themed)
            opt_ctrl_c = j.get('ctrl_c', opt_ctrl_c)
            opt_ctrl_x = j.get('ctrl_x', opt_ctrl_x)
            opt_ctrl_v = j.get('ctrl_v', opt_ctrl_v)
            opt_color = j.get('color', opt_color)
            # Shell options (json takes priority)
            self.shell_unix = j.get('shell_unix', self.shell_unix)
            self.shell_mac = j.get('shell_macos', self.shell_mac)
            self.shell_win = j.get('shell_windows', self.shell_win)
            self.codepage_win = j.get('codepage_windows', self.codepage_win)

        self.shell_unix = normalize_shell(self.shell_unix, SHELLS_UNIX_CHOICES, SHELL_UNIX)
        self.shell_win = normalize_shell(self.shell_win, SHELLS_WIN_CHOICES, SHELL_WIN)
        self.codepage_win = normalize_codepage(self.codepage_win)
        self._refresh_shell_str()


    def _refresh_shell_str(self):
        if IS_WIN:
            self.shell_str = self.shell_win
        else:
            self.shell_str = self.shell_mac if IS_MAC else self.shell_unix

    def save_ops(self, only_size=False):
        # Save json config
        j = {
            'colors': opt_colors,
            'esc_focuses_editor': opt_esc_focuses_editor,
            'show_caption': opt_show_caption,
            'themed': opt_themed,
            'ctrl_c': opt_ctrl_c,
            'ctrl_x': opt_ctrl_x,
            'ctrl_v': opt_ctrl_v,
            'color': opt_color,
            'shell_unix': self.shell_unix,
            'shell_macos': self.shell_mac,
            'shell_windows': self.shell_win,
            'codepage_windows': self.codepage_win,
        }
        with open(json_cfg, 'w', encoding='utf-8') as f:
            json.dump(j, f, indent=2)

    def config(self):
        self.save_ops()
        file_open(json_cfg)

    def _hide_bottom_panel(self):
        """Hide the whole bottom panel so no empty terminal area remains."""
        ed.cmd(cmds.cmd_HideBottomPanel)
        ed.focus()
        ed.cmd(cmds.cmd_RepaintEditor)

    def open(self):
        if not os_ok:
            return
        # Avoid creating duplicate terminal/panel when icon is clicked repeatedly.
        if self.terminals:
            t = self.get_active_terminal()
            if t is None:
                t = self.last_touched or self.terminals[-1]
                self.last_touched = t
            self.show_terminal(t)
            # Force redraw: CudaText may restore the old install.inf icon after a click.
            self._last_icon_state = None
            self._update_terminal_icons(active=t)
            return
        self.new_terminal_tab()
        # Do not rely on the state guard here: the state icon must be applied after
        # the bottom-panel tab is created and activated.
        if self.terminals:
            t = self.last_touched or self.terminals[-1]
            self._last_icon_state = None
            self._update_terminal_icons(active=t)

    def new(self):
        self.new_terminal_tab(focus=True)
        if self.terminals:
            t = self.last_touched or self.terminals[-1]
            self._last_icon_state = None
            self._update_terminal_icons(active=t)

    def close_all(self):
        for t in self.terminals[:]:
            try:
                t.close()
            except Exception:
                pass
        self.terminals = []
        self.last_touched = None
        self.h_menu = None
        # No terminals left: restore the inactive ExTerminal icon and clear the
        # guard so CudaText repaints the bottom-panel button immediately.
        self._last_icon_state = None
        self._update_terminal_icons()
        self._hide_bottom_panel()

    def _get_effective_codepage(self, shell=None):
        if not IS_WIN:
            return None
        if shell is None:
            shell = self.shell_win
        return resolve_windows_codepage(self.codepage_win, shell)

    def _get_encoding(self, shell=None):
        if not IS_WIN:
            return 'utf-8'
        cp = self._get_effective_codepage(shell)
        return encoding_for_codepage(cp)

    def _ensure_external_poll_timer(self):
        if getattr(self, '_external_poll_timer_started', False):
            return
        self._external_poll_timer_started = True
        try:
            timer_proc(TIMER_START, self._poll_external_terminals, EXTERNAL_POLL_INTERVAL, tag='exterminal_external')
        except Exception:
            self._external_poll_timer_started = False

    def _stop_external_poll_timer(self):
        if not getattr(self, '_external_poll_timer_started', False):
            return
        try:
            timer_proc(TIMER_STOP, self._poll_external_terminals, EXTERNAL_POLL_INTERVAL, tag='exterminal_external')
        except Exception:
            pass
        self._external_poll_timer_started = False

    def _poll_external_terminals(self, *args, **kwargs):
        # External emulators are separate processes. When the user closes the
        # zutty/kitty window, hide the bottom panel so CudaText never keeps an
        # empty ExTerminal area open.
        procs = getattr(self, '_external_processes', [])
        for proc in procs[:]:
            try:
                done = proc.poll() is not None
            except Exception:
                done = True
            if done:
                try:
                    procs.remove(proc)
                except Exception:
                    pass
        if not procs:
            self._stop_external_poll_timer()
            if not self.terminals:
                self._hide_bottom_panel()

    def _launch_external_terminal(self, shell_str):
        # Launch a GUI terminal emulator as a separate process, exactly once per
        # activation. CudaText can call the bottombar command twice in a row; a
        # short debounce prevents two zutty/kitty windows from one click.
        last_shell, last_time = getattr(self, '_last_external_launch', ('', 0.0))
        now = time.monotonic()
        if last_shell == shell_str and (now - last_time) < EXTERNAL_LAUNCH_DEBOUNCE:
            if DEBUG:
                _log('skip duplicate external launch: {}'.format(shell_str))
            return False

        try:
            import subprocess
            if _shell_exe_name(shell_str) == 'zutty':
                xres = os.path.expanduser('~/.Xresources')
                if os.path.isfile(xres):
                    try:
                        subprocess.run(['xrdb', '-merge', xres], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
                    except Exception:
                        pass

            # Split command line correctly: 'zutty -e bash' must not become one
            # executable name (that would create two windows or fail to start).
            try:
                cmd = shlex.split(shell_str)
            except Exception:
                cmd = [shell_str]
            if not cmd:
                return False

            # Launch detached so it doesn't block CudaText / doesn't tie to embedded PTY.
            proc = subprocess.Popen(cmd, start_new_session=True)  # pylint: disable=consider-using-with
            self._last_external_launch = (shell_str, now)
            if not hasattr(self, '_external_processes'):
                self._external_processes = []
            self._external_processes.append(proc)
            self._ensure_external_poll_timer()
            msg_status(_('ExTerminal: launched external terminal: {}').format(shell_str))

            # External emulator has no embedded CudaText dialog. Hide the bottom
            # panel so it never leaves an empty ExTerminal panel area.
            if not self.terminals:
                self._hide_bottom_panel()
            return True
        except Exception as e:
            msg_box(_('ExTerminal: cannot launch terminal:\n{}\n{}').format(shell_str, e), MB_OK+MB_ICONERROR)
            return False

    def _next_terminal_number(self):
        # Reuse lowest free number in 1..TERMINALS_LIMIT so badges stay 1..4.
        used = set()
        for t in self.terminals:
            n = _terminal_number(getattr(t, 'name', ''))
            if n > 0:
                used.add(n)
        for n in range(1, TERMINALS_LIMIT + 1):
            if n not in used:
                return n
        return len(self.terminals) + 1

    def new_terminal_tab(self, focus=False):
        self._refresh_shell_str()

        # GUI terminal emulators (kitty/zutty etc.) cannot be embedded into ExTerminal's
        # memo widget; launch them externally. Do not add an empty in-app dialog.
        if (not IS_WIN) and is_external_terminal(self.shell_str):
            self._launch_external_terminal(self.shell_str)
            # CudaText may have restored the bottom-panel button image; reset the
            # guard so the permanent start icon is redrawn after the launch.
            self._last_icon_state = None
            self._update_terminal_icons()
            return

        if len(self.terminals) >= TERMINALS_LIMIT:
            msg_box(_("More than {} terminals is not supported yet.").format(TERMINALS_LIMIT), MB_OK+MB_ICONINFO)
            return
        Terminal.themed = opt_themed
        self.set_font_size()

        term_number = self._next_terminal_number()
        codepage = self._get_effective_codepage(self.shell_str) if IS_WIN else None
        encoding = self._get_encoding(self.shell_str)
        t = Terminal("ExTerminal {}".format(term_number),
            self.shell_str,
            opt_esc_focuses_editor,
            fn_icon,
            opt_colors,
            opt_show_caption,
            opt_ctrl_c,
            opt_ctrl_v,
            opt_ctrl_x,
            encoding=encoding,
            codepage=codepage,
            color=opt_color
            )
        t.form_show_callback = self.form_show_callback
        t.close_callback = self.on_terminal_close

        # Append before open(): open() activates bottom panel and may trigger on_show callback.
        self.terminals.append(t)
        self.last_touched = t
        t.open()
        # Force icon refresh after panel creation/activation.
        self._last_icon_state = None
        self._update_terminal_icons(active=t)
        if focus:
            try:
                t.memo.focus()
            except Exception:
                pass
            # Focus can change active state; refresh again.
            self._last_icon_state = None
            self._update_terminal_icons(active=t)

    def form_show_callback(self, t):
        # Called by Terminal when its form is shown/activated.
        self.last_touched = t
        # Force refresh: CudaText may have repainted panel state.
        self._last_icon_state = None
        self._update_terminal_icons(active=t)

    def _icon_for_terminal(self, term, active=False):
        # Return icon path for a terminal tab.
        # Always derive from the canonical base icon (ex_terminal.png).
        # _ensure_numbered_icon() selects active/inactive variant by name.
        base = fn_icon
        n = _terminal_number(getattr(term, 'name', ''))
        if n <= 0:
            # Unnamed/start control is always the chevron mark, never a number.
            return fn_icon_start
        # First/new terminals must show their number badge (including terminal 1).
        return _ensure_numbered_icon(base, n, active=active)

    def _set_bottompanel_icon(self, name, icon_path, hint):
        # CudaText redraws bottom-panel buttons when their imagelist index changes.
        # Use a cached index so refreshes never mutate the shared imagelist again.
        try:
            idx = _bottompanel_icon_index(icon_path)
            if idx >= 0:
                app_proc(PROC_BOTTOMPANEL_SET_PROP, (name, idx, hint))
                if DEBUG:
                    _log('set bottompanel name={} icon={} index={} hint={}'.format(
                        name, os.path.basename(icon_path or ''), idx, hint))
                return True
            # Compatibility fallback for CudaText builds that accept a path.
            app_proc(PROC_BOTTOMPANEL_SET_PROP, (name, icon_path, hint))
            return True
        except Exception:
            return False

    def _update_terminal_icons(self, active=None):
        # Update terminal bottom-panel icons and hints.
        # - Each icon path is converted once to an imagelist index and cached, so
        #   redraws do not add new images or disturb other sidebar buttons.
        # - Main ExTerminal button is the permanent "start" control (terminal 0):
        #   it always uses fn_icon_start (red outline + chevron badge), whether
        #   terminals exist or not. It is never re-enumerated as a terminal.
        # - Per-terminal tabs use active/inactive numbered icon files, so the
        #   first opened terminal shows badge "1".
        # - _last_icon_state prevents repeated updates; callers that must force a
        #   repaint set it to None before calling this method.
        if DEBUG:
            _log(f'_update_terminal_icons called: active={active}, terminals={len(self.terminals)}')
        if not self.terminals:
            state = ('empty', fn_icon_start)
            if getattr(self, '_last_icon_state', None) == state:
                return
            self._last_icon_state = state
            try:
                self._set_bottompanel_icon('ExTerminal', fn_icon_start, 'ExTerminal')
            except Exception:
                pass
            return

        if active is None:
            active = self.last_touched if self.last_touched in self.terminals else self.terminals[-1]

        # Main button stays the started icon (red outlined chevron) at all times.
        # The active terminal is indicated by its own tab icon/hint, never by
        # re-enumerating the start button.
        main_icon = fn_icon_start
        names = tuple(getattr(tt, 'name', '') for tt in self.terminals)
        active_name = getattr(active, 'name', '')
        state = ('terms', names, active_name, len(self.terminals), main_icon)
        if getattr(self, '_last_icon_state', None) == state:
            return
        self._last_icon_state = state

        # Per-terminal tab icons/hints.
        for tt in self.terminals:
            is_active = active is tt
            icon = self._icon_for_terminal(tt, active=is_active)
            n = _terminal_number(getattr(tt, 'name', ''))
            if len(self.terminals) > 1 and n > 0:
                hint = '{} ({} of {}, {})'.format(tt.name, n, len(self.terminals), 'active' if is_active else 'inactive')
            else:
                hint = tt.name + (' (active)' if is_active else '')
            if DEBUG:
                _log('set icon name={} active={} n={} icon={}'.format(tt.name, is_active, n, icon))
            try:
                self._set_bottompanel_icon(tt.name, icon, hint)
            except Exception:
                pass

        # Main ExTerminal button: state icon + count hint.
        try:
            n_total = len(self.terminals)
            if n_total > 1:
                anum = _terminal_number(getattr(active, 'name', ''))
                if anum <= 0:
                    anum = n_total
                hint = 'ExTerminal (active {} of {})'.format(anum, n_total)
            else:
                hint = 'ExTerminal (1 terminal)'
            if DEBUG:
                _log('set main icon={} hint={}'.format(os.path.basename(main_icon), hint))
            self._set_bottompanel_icon('ExTerminal', main_icon, hint)
        except Exception:
            pass

    def ensure_at_least_one_terminal(self, focus=False):
        # ensure there is at least one terminal
        if len(self.terminals) == 0:
            self.new_terminal_tab(focus=focus)
            # wait for shell
            while self.terminals[0].shell is None:
                app_proc(PROC_IDLE, '')
                if self.terminals[0].shell is False:
                    # error while executing shell, break from loop
                    break

    def get_active_terminal(self):
        self.ensure_at_least_one_terminal()

        # return visible one
        for t in self.terminals:
            if dlg_proc(t.h_dlg, DLG_PROP_GET)['vis']:
                return t

        # if terminals are hidden
        return self.last_touched

    def show_terminal(self, t):
        app_proc(PROC_BOTTOMPANEL_ACTIVATE, t.name)
        self.last_touched = t
        # Panel activation can restore the original install.inf button icon.
        # Clear the guard so the active state icon is drawn every time.
        self._last_icon_state = None
        self._update_terminal_icons(active=t)

    def run_selection(self):
        t = self.get_active_terminal()
        if t:
            self.show_terminal(t)

            txt = ed.get_text_sel()
            if txt:
                for line in txt.split('\n'):
                    t.write(line+'\r')
            else: # if no selection -> run whole line
                caret = ed.get_carets()[0]
                x, y = caret[0:2]
                txt = ed.get_text_line(y).rstrip('\n')
                if txt:
                    t.write(txt+'\r')
                # move caret down
                if y+1 < ed.get_line_count():
                    ed.set_caret(x, y+1)

    def run_current_file(self):
        fn = ed.get_prop(PROP_FN, '')
        if fn:
            t = self.get_active_terminal()
            if t:
                self.show_terminal(t)
                t.write('"'+fn+'"\r')

    def cd_current_file_directory(self):
        fn = ed.get_prop(PROP_FN, '')
        head, _tail = os.path.split(fn)
        if fn:
            t = self.get_active_terminal()
            if t:
                self.show_terminal(t)
                t.write('cd "' + head + '"\r')

    def toggle_focus(self):
        if len(self.terminals) == 0:
            self.ensure_at_least_one_terminal(focus=True)
            return

        t = self.get_active_terminal()
        if t is None:
            return
        if not t.memo.get_prop(PROP_FOCUSED):
            self.show_terminal(t)
            t.memo.focus()
        else:
            ed.focus()

    def on_terminal_close(self, term):
        # Close terminal instance and remove from list (used by panel close button).
        try:
            name = getattr(term, 'name', None)
        except Exception:
            name = None
        for t in self.terminals[:]:
            if t is term or (name and t.name == name):
                try:
                    t.close()
                except Exception:
                    pass
                try:
                    self.terminals.remove(t)
                except Exception:
                    pass
                if not self.terminals:
                    self.h_menu = None
                    self.last_touched = None
                    # Restore the inactive main icon after closing the last terminal.
                    self._last_icon_state = None
                    self._update_terminal_icons()
                    # Avoid empty bottom-panel area after closing last terminal.
                    self._hide_bottom_panel()
                    try:
                        ed.action(EDACTION_UPDATE)
                    except Exception:
                        pass
                    try:
                        # nudge repaint of current editor group
                        ed.cmd(cmds.cmd_RepaintEditor)
                    except Exception:
                        pass
                else:
                    # activate another remaining terminal
                    try:
                        self.show_terminal(self.terminals[-1])
                    except Exception:
                        self._update_terminal_icons(active=self.terminals[-1])
                return

    def close_terminal(self, caption):
        for t in self.terminals[:]:
            if t.name == caption:
                try:
                    t.close()
                except Exception:
                    pass
                try:
                    self.terminals.remove(t)
                except Exception:
                    pass
                # Refresh sidebar/bottom-panel state after removal.
                self.last_touched = None
                self._last_icon_state = None
                try:
                    # Activate the last remaining terminal, or 'Console' if none left.
                    if self.terminals:
                        next_t = self.terminals[-1]
                        self.last_touched = next_t
                        self.show_terminal(next_t)
                    else:
                        # Show Console panel to avoid empty area.
                        self._hide_bottom_panel()
                except Exception:
                    pass
                try:
                    ed.focus()
                except Exception:
                    pass
                try:
                    ed.action(EDACTION_UPDATE)
                except Exception:
                    pass
                try:
                    ed.cmd(cmds.cmd_RepaintEditor)
                except Exception:
                    pass
                # Keep the state icon correct: active icon if terminals remain,
                # inactive icon only when the last terminal was closed.
                self._last_icon_state = None
                self._update_terminal_icons(active=self.last_touched or (self.terminals[-1] if self.terminals else None))
                return

    def _menu_mark(self, cond):
        # return '✓ ' if cond else ''
        # return '✓ ' if cond else ' 🔲 '
        return '✅ ' if cond else '🔲 '

    def _set_shell_unix(self, shell):
        self.shell_unix = normalize_shell(shell, SHELLS_UNIX_CHOICES, SHELL_UNIX)
        self._refresh_shell_str()
        self.save_ops()
        msg_status(_('ExTerminal: shell set to {} (next terminal session)').format(self.shell_unix))

    def _set_shell_win(self, shell):
        self.shell_win = shell
        self._refresh_shell_str()
        self.save_ops()

    def _toggle_color(self):
        global opt_color, opt_colors
        opt_color = not opt_color
        opt_colors = not opt_colors
        # Update existing terminals' opt_color attribute
        for t in self.terminals:
            t.opt_color = opt_color
        self.save_ops()
        msg_status(_('ExTerminal: color = {} (new sessions)').format('ON' if opt_color else 'OFF'))

    def _toggle_show_caption(self):
        global opt_show_caption
        opt_show_caption = not opt_show_caption
        self.save_ops()
        # apply to existing terminals
        for t in self.terminals:
            try:
                t.opt_show_caption = opt_show_caption
                dlg_proc(t.h_dlg, DLG_CTL_PROP_SET, name='header', prop={'vis': opt_show_caption})
            except Exception:
                pass
        msg_status(_('ExTerminal: header bar = {}').format('ON' if opt_show_caption else 'OFF'))

    def _is_zutty_selected(self):
        return _base_name(self.shell_unix) == 'zutty'

    def zutty_apply_xresources(self):
        xres = os.path.expanduser('~/.Xresources')
        if not os.path.isfile(xres):
            msg_status(_('ExTerminal: ~/.Xresources not found'))
            return
        try:
            import subprocess
            r = subprocess.run(['xrdb', '-merge', xres], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
            if r.returncode == 0:
                msg_status(_('ExTerminal: xrdb -merge ~/.Xresources applied (used at next zutty session)'))
            else:
                err = (r.stderr or b'').decode('utf-8', errors='replace').strip()
                msg_status(_('ExTerminal: xrdb failed: {}').format(err or r.returncode))
        except Exception as e:
            msg_status(_('ExTerminal: xrdb failed: {}').format(e))

    def zutty_open_xresources(self):
        xres = os.path.expanduser('~/.Xresources')
        if not os.path.isfile(xres):
            # create empty file so user can edit it
            try:
                with open(xres, 'w', encoding='utf-8') as f:
                    f.write('')
            except Exception:
                pass
        file_open(xres)


    def zutty_open_config_help(self):
        fn = os.path.join(os.path.dirname(__file__), 'docs', 'Configure_Zutty.md')
        if os.path.isfile(fn):
            file_open(fn)
        else:
            msg_status(_('ExTerminal: Configure_Zutty.md not found'))

    def _set_codepage_win(self, codepage):
        self.codepage_win = normalize_codepage(codepage)
        self.save_ops()
        cp = self._get_effective_codepage(self.shell_win)
        # Apply immediately to active terminal (best-effort)
        t = self.last_touched
        if t is None:
            for tt in self.terminals:
                if dlg_proc(tt.h_dlg, DLG_PROP_GET).get('vis'):
                    t = tt
                    break
        if t and IS_WIN and cp:
            try:
                # Apply immediately to active terminal (best-effort).
                # Update runtime encoding so subsequent I/O is decoded/encoded correctly.
                t.codepage = cp
                t.encoding = encoding_for_codepage(cp)
                if hasattr(t, 'shell') and t.shell and hasattr(t.shell, 'encoding'):
                    t.shell.encoding = t.encoding
                if is_cmdexe(getattr(t, 'shell_str', self.shell_win)):
                    t.write('chcp %d\r' % cp)
                elif is_powershell(getattr(t, 'shell_str', self.shell_win)):
                    # Also try to update console encodings in PowerShell session.
                    if int(cp) == 65001:
                        t.write('chcp 65001 | Out-Null; [Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); [Console]::InputEncoding=[System.Text.UTF8Encoding]::new()\r')
                    else:
                        t.write('chcp %d\r' % cp)
            except Exception:
                pass
        msg_status(_('ExTerminal: Windows code page set to {}').format(self.codepage_win))

    def on_sidebar_popup(self, ed_self, caption):
        if 'ExTerminal' in caption:
            if self.h_menu is None:
                self.h_menu = menu_proc(0, MENU_CREATE)
            else:
                menu_proc(self.h_menu, MENU_CLEAR)
            menu_proc(self.h_menu, MENU_ADD, caption=_(" 💻 New terminal"), command=self.new )

            # Shell selection submenu
            if IS_WIN:
                h_shell = menu_proc(self.h_menu, MENU_ADD, caption=_("Shell (Windows)"), command='')
                for sh in SHELLS_WIN_CHOICES:
                    cap = self._menu_mark(_base_name(self.shell_win) == _base_name(sh)) + sh
                    menu_proc(h_shell, MENU_ADD, caption=cap, command=lambda s=sh: self._set_shell_win(s))
            else:
                h_shell = menu_proc(self.h_menu, MENU_ADD, caption=_("Shell (Linux)"), command='')
                for sh in SHELLS_UNIX_CHOICES:
                    cap = self._menu_mark(_base_name(self.shell_unix) == _base_name(sh)) + sh
                    menu_proc(h_shell, MENU_ADD, caption=cap, command=lambda s=sh: self._set_shell_unix(s))

                # Zutty configuration submenu (Linux) - hidden per user request
                # h_zutty = menu_proc(self.h_menu, MENU_ADD, caption=_("Zutty config"), command='')
                # menu_proc(h_zutty, MENU_ADD, caption=_("Apply X resources (xrdb -merge ~/.Xresources)"), command=self.zutty_apply_xresources)
                # menu_proc(h_zutty, MENU_ADD, caption=_("Open ~/.Xresources"), command=self.zutty_open_xresources)
                # menu_proc(h_zutty, MENU_ADD, caption=_("Open Configure_Zutty.md"), command=self.zutty_open_config_help)
                # keep visible but indicate it matters for zutty; command is harmless
                # (no MENU_SET_ENABLED API used here for portability)

            # Color toggle (applies to new terminal sessions)
            menu_proc(self.h_menu, MENU_ADD, caption=self._menu_mark(opt_color) + _("Color (ls --color=auto)"), command=self._toggle_color)
            menu_proc(self.h_menu, MENU_ADD, caption=self._menu_mark(opt_show_caption) + _("Show terminal header bar"), command=self._toggle_show_caption)

            # Code page submenu (Windows)
            if IS_WIN:
                h_cp = menu_proc(self.h_menu, MENU_ADD, caption=_("Code page (Windows)"), command='')
                detected = get_windows_console_cp()
                auto_label = _("Auto (detected)")
                if detected:
                    auto_label = _("Auto (detected: {})").format(detected)
                cp_items = [
                    (CODEPAGE_AUTO, auto_label),
                    ('850', '850 (OEM)'),
                    ('866', '866 (CP-866, DOS Cyrillic)'),
                    ('65001', '65001 (UTF-8)'),
                ]
                for val, label in cp_items:
                    cap = self._menu_mark(normalize_codepage(self.codepage_win) == val) + label
                    menu_proc(h_cp, MENU_ADD, caption=cap, command=lambda v=val: self._set_codepage_win(v))
            # Close all terminals separator + command
            menu_proc(self.h_menu, MENU_ADD, caption='-')  # separator before
            menu_proc(self.h_menu, MENU_ADD, caption=_(" ❌ Close ALL terminals ❌ "), command=self.close_all)
            menu_proc(self.h_menu, MENU_ADD, caption='-')  # separator after
            menu_proc(self.h_menu, MENU_ADD, caption='-')
            # Add Configuration menu entry
            menu_proc(self.h_menu, MENU_ADD, caption=_(" ⚙️ Configuration"), command=self.config )
            h_menu_close = menu_proc(self.h_menu, MENU_ADD, caption=_(" ❌ Close selected terminal"), command=lambda: self.close_terminal(caption) )
            if not self.terminals:
                menu_proc(h_menu_close, MENU_SET_ENABLED, command=False)
            else:
                menu_proc(h_menu_close, MENU_SET_ENABLED, command=True)
            menu_proc(self.h_menu, MENU_SHOW)

    def on_state(self, ed_self, state):
        if state == APPSTATE_CONFIG_REREAD:
            self.load_ops()
            self.set_font_size()
        elif state == APPSTATE_THEME_UI:
            Terminal.themed = opt_themed
            for t in self.terminals:
                t.set_theme_colors()

    def set_font_size(self):
        _os_suffix = app_proc(PROC_GET_OS_SUFFIX, '')
        Terminal.font_size = get_opt('font_size'+_os_suffix)
