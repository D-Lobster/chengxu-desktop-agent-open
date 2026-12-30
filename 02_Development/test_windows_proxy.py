"""Run the Windows Tunnel tests through the existing unittest discovery job."""
import pathlib
import subprocess
import sys
import unittest


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell only")
class WindowsTunnelProxyTests(unittest.TestCase):
    def test_tunnel_proxy(self):
        script = pathlib.Path(__file__).with_name("Test-Chengxu-Proxy.ps1")
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-File", str(script)],
            check=True, timeout=30,
        )
