"""Install the verified Windows rehearsal for the current user."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from integrity import read_manifest, verify


def install(pack, root, *, shortcut=True):
    manifest=read_manifest(pack)
    if os.name!='nt' or manifest['target']!='windows-x64':
        raise ValueError('This installer requires 64-bit Windows.')
    root.mkdir(parents=True,exist_ok=True)
    target=root/manifest['build']
    if not target.exists():
        with TemporaryDirectory(prefix='agora-',dir=root) as staging:
            application=Path(staging)/'app'
            copied = verify(pack, install_to=application)
            if copied['build'] != manifest['build']:
                raise ValueError('The package changed during installation.')
            application.rename(target)
    else:
        verify(target)
    if shortcut:
        script = ("$folder = [Environment]::GetFolderPath('Programs')\n"
                  "$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $folder 'Agora Rehearsal.lnk'))\n"
                  "$shortcut.TargetPath = $env:AGORA_DESKTOP_HOST\n"
                  "$shortcut.Arguments = '-I -B \"' + $env:AGORA_DESKTOP_ENTRY + '\"'\n"
                  "$shortcut.WorkingDirectory = $env:AGORA_DESKTOP_ROOT\n"
                  "$shortcut.Save()")
        subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],check=True,
                       env=dict(os.environ,AGORA_DESKTOP_HOST=str(target/'runtime/python.exe'),
                           AGORA_DESKTOP_ENTRY=str(target/'launcher.py'),AGORA_DESKTOP_ROOT=str(target)),
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(os.environ['LOCALAPPDATA'])/'Programs/AgoraRehearsal')
    parser.add_argument('--no-shortcut',action='store_true')
    args=parser.parse_args()
    print(install(ROOT,args.root.resolve(),shortcut=not args.no_shortcut))
