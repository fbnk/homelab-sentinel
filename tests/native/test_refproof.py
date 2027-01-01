import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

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

    def test_host_identity_bound_to_observed_image_and_workflow(self):
        env = {"GITHUB_ACTIONS":"true", "RUNNER_ENVIRONMENT":"github-hosted", "RUNNER_OS":"Linux",
               "GITHUB_REPOSITORY":"fbnk/homelab-sentinel", "GITHUB_EVENT_NAME":"push",
               "GITHUB_REF":"refs/heads/review/systemd255-refproof-execution-v3",
               "ImageOS":"ubuntu24", "ImageVersion":"20261129.29.1"}
        for good in ("runnervmdxvd2", "fv-az1-2", "runner-7ABC", "runnervmxyz987"):
            P.check_host_identity(good, good, env)
        for name in env:
            with self.subTest(name=name), self.assertRaises(P.SafetyError):
                P.check_host_identity("runnervmdxvd2", "runnervmdxvd2", env|{name:"unexpected"})
        for bad in ("test01", "lab01", "lab02", "LAB03", "TEST99", "", "runner!aaaa", "runner.", "-host", "host-", "a"*64, "one/two"):
            with self.subTest(host=bad), self.assertRaises(P.SafetyError):
                P.check_host_identity(bad,bad,env)
        with self.assertRaises(P.SafetyError):
            P.check_host_identity("runnervmdxvd2", "runnervmabc12", env)

    def test_manager_cleanup_must_prove_exact_absence(self):
        unit = "hsrefproof" + "ab" * 16 + "fast.service"
        fields = dict(Id=unit, LoadState="not-found", ActiveState="inactive", SubState="dead",
                      MainPID="0", Refs="", DropInPaths="", Job="", FragmentPath="")
        def output(values, rc=0):
            return SimpleNamespace(returncode=rc, stdout="".join(f"{k}={v}\n" for k,v in values.items()))
        for rc in (0,1,4):
            with patch.object(P,"ctl",return_value=output(fields,rc)):
                P.assert_removed(unit)
        for name,value in dict(Id="foreign.service",LoadState="loaded",ActiveState="active",
                               SubState="running",MainPID="100",Refs=":1.23",DropInPaths="/foreign",
                               Job="17",FragmentPath="/foreign").items():
            with self.subTest(name=name), patch.object(P,"ctl",return_value=output(fields|{name:value})):
                with self.assertRaises(P.SafetyError): P.assert_removed(unit)
        with patch.object(P,"ctl",return_value=output(fields,2)):
            with self.assertRaises(P.SafetyError): P.assert_removed(unit)
        with patch.object(P,"ctl",return_value=output({k:v for k,v in fields.items() if k!="Refs"})):
            with self.assertRaises(P.SafetyError): P.assert_removed(unit)

    def test_negative_is_exact(self):
        def fail():
            raise P.SafetyError("expected")
        P.reject(fail,"expected")
        for f,reason in ((lambda:None,"expected"),(fail,"different")):
            with self.assertRaises(P.SafetyError):
                P.reject(f,reason)

if __name__=="__main__":
    unittest.main()
