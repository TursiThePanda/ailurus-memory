# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build of the macOS TRIAL app: a FOLDER inside Ailurus Memory Trial.app
(not one file -- a onefile build unpacks itself to a temp directory on every start,
which a signed app must not do), menu-bar only, arm64 only.

It mirrors ai-memory.spec, which stays Windows/Linux. The reasons its hiddenimports exist
apply here unchanged: the server half is this same program run again as `_serve-app`,
and the admin web is reached through Starlette at request time, so static analysis sees
neither. Keep the two lists in step.

Environment (set by build_macos.sh):
    AILURUS_APP_VERSION   written to the bundle's version keys
    AILURUS_SPARKLE_FEED_URL, AILURUS_SPARKLE_PUBLIC_KEY
                          written to Info.plist (SUFeedURL, SUPublicEDKey) when both are set;
                          the public key only, the private one never comes near this file
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))
VERSION = os.environ.get('AILURUS_APP_VERSION', '0.0.0')
NAME = 'Ailurus Memory Trial'
BUNDLE_ID = 'io.github.tursithepanda.ailurus-memory.trial'

DATAS = [(os.path.join(ROOT, 'ai_memory', 'assets', f), os.path.join('ai_memory', 'assets'))
         for f in ('ai-memory-64.png', 'ai-memory.svg', 'ailurus.svg', 'ram-favicon.svg')]
HIDDEN = [
    'ai_memory.server.app', 'ai_memory.server.server', 'ai_memory.server.tls',
    'ai_memory.web.webapp',
    'ai_memory.core.store', 'ai_memory.core.crypto', 'ai_memory.features.lint',
    'ai_memory.features.sections', 'ai_memory.web.i18n', 'ai_memory.core.unlock',
    'ai_memory.core.paths', 'ai_memory.desktop.wizard', 'ai_memory.manage',
    'ai_memory.features.backup', 'ai_memory.features.embed', 'ai_memory.features.semantic',
    'ai_memory.features.export', 'ai_memory.core.keystore', 'ai_memory.server.netconf',
    'ai_memory.features.timeline', 'ai_memory.features.reminders',
    'ai_memory.features.clock', 'tzdata',
    'keyring.backends.macOS', 'keyring.backends.chainer', 'keyring.backends.fail',
    'ai_memory.core.version',
    'uvicorn.loops.auto', 'uvicorn.protocols.http.auto',
    'uvicorn.protocols.websockets.auto', 'uvicorn.lifespan.on',
    # the front end, imported by entry_mac.py only when started without arguments
    'ai_memory.desktop.mac', 'ai_memory.desktop.tray',
    'AppKit', 'Foundation', 'objc', 'PyObjCTools.AppHelper',
]
# tkinter: the dialogs are NSAlert. numpy and friends: the semantic layer is left out,
# exactly as in the Windows build.
EXCLUDES = ['tkinter', '_tkinter', 'onnxruntime', 'numpy', 'tokenizers', 'PySide6',
            'shiboken6', 'PIL', 'pystray']

a = Analysis(
    [os.path.join(SPECPATH, 'entry_mac.py')],
    pathex=[ROOT],
    binaries=[],
    datas=DATAS,
    hiddenimports=HIDDEN,
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,          # onedir: the binaries go to COLLECT
    name='ailurus-memory-trial',
    debug=False,
    strip=False,
    upx=False,
    console=False,                  # windowed; the command line still works from a shell
    argv_emulation=False,
    target_arch='arm64',
    codesign_identity=None,         # build_macos.sh signs, each binary separately
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='ailurus-memory-trial')

SPARKLE_PLIST = {}
if os.environ.get('AILURUS_SPARKLE_FEED_URL') and os.environ.get('AILURUS_SPARKLE_PUBLIC_KEY'):
    SPARKLE_PLIST = {
        'SUFeedURL': os.environ['AILURUS_SPARKLE_FEED_URL'],
        'SUPublicEDKey': os.environ['AILURUS_SPARKLE_PUBLIC_KEY'],
        'SUEnableAutomaticChecks': False,     # only the menu item checks
        'SUAutomaticallyUpdate': False,
        'SUScheduledCheckInterval': 0,
    }
    if os.environ['AILURUS_SPARKLE_FEED_URL'].startswith(('http://127.0.0.1', 'http://localhost')):
        # the trial's own update source on this Mac: plain http, allowed for the local network only
        SPARKLE_PLIST['NSAppTransportSecurity'] = {'NSAllowsLocalNetworking': True}

app = BUNDLE(
    coll,
    name=NAME + '.app',
    bundle_identifier=BUNDLE_ID,
    version=VERSION,
    info_plist={
        'CFBundleName': NAME,
        'CFBundleDisplayName': NAME,
        'CFBundleShortVersionString': VERSION,
        'CFBundleVersion': VERSION,
        'LSUIElement': True,                  # menu bar only: no Dock icon, no app menu
        'LSMinimumSystemVersion': '13.0',
        'NSHighResolutionCapable': True,
        **SPARKLE_PLIST,
    },
)
