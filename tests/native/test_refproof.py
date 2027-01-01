import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SOURCE = HERE/"sandbox_runner.py"
spec = importlib.util.spec_from_file_location("refproof",HERE/"refunit-proof.py")
P = importlib.util.module_from_spec(spec); spec.loader.exec_module(P)

class Offline(unittest.TestCase):
    def test_exact_source(self):
        names={"hsrefproof"+"ab"*16+"fast.service"}
        with patch.object(P,"ctl",side_effect=AssertionError("systemctl forbidden")):
            ns,diag=P.source_definitions(SOURCE,names)
            self.assertEqual(len(ns["_EXIT_FIELDS"]),13)
            self.assertEqual(ns["UnitReferences"].allowed,
                             {"homelab-sentinel-oss.service","homelab-sentinel-oss-helper.service"})
            self.assertEqual(diag,[None,None,None])
            with self.assertRaises(P.SafetyError):
                ns["systemctl"]("show","--all","--property="+",".join(ns["_EXIT_FIELDS"]),"foreign",timeout=1)

    def test_wrong_blob_and_nonregular(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            p=root/"source"
            p.write_bytes(SOURCE.read_bytes()[:-1]+b" ")
            with self.assertRaises(P.SafetyError):
                P.source_definitions(p,set())
            symlink=root/"link"
            symlink.symlink_to(SOURCE)
            with self.assertRaises(OSError):
                P.source_definitions(symlink,set())
            fifo=root/"fifo"
            os.mkfifo(fifo)
            with self.assertRaises(P.SafetyError):
                P.source_definitions(fifo,set())

    def test_name_and_payload(self):
        base="hsrefproof"+"12"*16
        names=[base+mode+".service" for mode in P.MODES]
        P.validate_names(names)
        for bad in (["homelab-sentinel-oss.service"],[names[0],names[0]],[]):
            with self.assertRaises(P.SafetyError):
                P.validate_names(bad)
        for mode in P.MODES:
            data=P.unit_data(Path("/run")/base,mode).decode()
            self.assertIn("Type=oneshot",data)
            self.assertIn("TimeoutStartSec=10s",data)
            self.assertIn("CollectMode=inactive-or-failed",data)
            self.assertIn("ExecStart=/usr/bin/python3 -I /run/"+base+"/payload.py",data)
        with self.assertRaises(P.SafetyError):
            P.unit_data(Path("/run/foreign"),"fast")
        compile(P.PAYLOAD,"payload","exec")

    def test_disabled_native_entry_without_guard(self):
        env={}
        result=subprocess.run([sys.executable,"-I",str(HERE/"refunit-proof.py"),
                     "--source",str(SOURCE),"--native-github-hosted-ubuntu-24.04",
                     "--hostname","test01"],env=env,text=True,capture_output=True,timeout=2)
        self.assertEqual(result.returncode,2)
        self.assertIn("HOLD:",result.stderr)

    def test_negative_is_exact(self):
        def fail():
            raise P.SafetyError("expected")
        P.reject(fail,"expected")
        for f,reason in ((lambda:None,"expected"),(fail,"different")):
            with self.assertRaises(P.SafetyError):
                P.reject(f,reason)

if __name__=="__main__":
    unittest.main()
