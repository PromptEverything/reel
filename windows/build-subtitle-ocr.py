"""Rebuild the Windows subtitle reader using the .NET Framework and Windows metadata."""
import os
from pathlib import Path
import subprocess

here = Path(__file__).resolve().parent
windows = Path(os.environ['SystemRoot'])
framework = windows / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319'
metadata = windows / 'System32' / 'WinMetadata'
gac = windows / 'Microsoft.NET' / 'assembly' / 'GAC_MSIL'
references = [framework / 'System.Web.Extensions.dll']
for name in ('System.Runtime', 'System.Runtime.WindowsRuntime', 'System.Runtime.InteropServices.WindowsRuntime'):
    references.append(next((gac / name).glob('*/' + name + '.dll')))
for name in ('Foundation', 'Storage', 'Graphics', 'Media', 'Globalization'):
    references.append(metadata / ('Windows.' + name + '.winmd'))
subprocess.run([str(framework / 'csc.exe'), '/nologo', '/optimize+', '/target:exe',
                '/out:' + str(here / 'ReelSubtitleOcr.exe'),
                *('/reference:' + str(ref) for ref in references),
                str(here / 'ReelSubtitleOcr.cs')], check=True)
