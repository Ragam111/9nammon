"""deploy/windows: the Task Scheduler template for core_governor.py watch and its installer."""

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
XML = ROOT / "deploy" / "windows" / "lca-governor-task.xml"
PS1 = ROOT / "deploy" / "windows" / "install-governor-task.ps1"
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
COMMAND = ('-d Ubuntu -- bash -lc "cd ~/9nammon-git && python3 scripts/core_governor.py watch '
           '--log ~/lca-governor.log"')


class TaskXmlTests(unittest.TestCase):
    def setUp(self):
        self.raw = XML.read_bytes()
        self.root = ET.fromstring(self.raw)

    def text(self, path):
        el = self.root.find(path, NS)
        self.assertIsNotNone(el, path)
        return el.text

    def test_declaration_matches_encoding(self):
        self.assertTrue(self.raw.startswith(b'<?xml version="1.0" encoding="UTF-8"?>'))
        self.raw.decode("ascii")  # plain ASCII: reads the same as UTF-8 or ANSI in Windows PowerShell
        self.assertEqual(self.root.tag, "{%s}Task" % NS["t"])

    def test_one_instance_no_time_limit_restarts(self):
        self.assertEqual(self.text("t:Settings/t:MultipleInstancesPolicy"), "IgnoreNew")
        self.assertEqual(self.text("t:Settings/t:ExecutionTimeLimit"), "PT0S")
        self.assertEqual(self.text("t:Settings/t:RestartOnFailure/t:Interval"), "PT1M")
        self.assertEqual(self.text("t:Settings/t:RestartOnFailure/t:Count"), "3")
        self.assertEqual(self.text("t:Settings/t:StopIfGoingOnBatteries"), "false")

    def test_least_privilege_interactive_no_password(self):
        self.assertEqual(self.text("t:Principals/t:Principal/t:RunLevel"), "LeastPrivilege")
        self.assertEqual(self.text("t:Principals/t:Principal/t:LogonType"), "InteractiveToken")
        self.assertNotIn(b"HighestAvailable", self.raw)
        self.assertNotIn(b"Password", self.raw)
        self.assertNotIn(b"S4U", self.raw)

    def test_logon_trigger(self):
        self.assertIsNotNone(self.root.find("t:Triggers/t:LogonTrigger", NS))
        self.assertIsNone(self.root.find("t:Triggers/t:BootTrigger", NS))  # would need "run whether logged on"

    def test_command(self):
        self.assertEqual(self.text("t:Actions/t:Exec/t:Command"), "wsl.exe")
        self.assertEqual(self.text("t:Actions/t:Exec/t:Arguments"), COMMAND)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.ps = PS1.read_text(encoding="ascii")  # ASCII: Windows PowerShell 5.1 reads it correctly

    def test_registers_for_current_user_and_explains_removal(self):
        self.assertRegex(self.ps, r'\[string\]\$Distro = "Ubuntu"')
        self.assertIn("Register-ScheduledTask -Xml $doc.OuterXml -TaskName $TaskName", self.ps)
        self.assertIn('"LCA Core Governor"', self.ps)
        self.assertIn("Unregister-ScheduledTask", self.ps)
        self.assertIn("WindowsIdentity]::GetCurrent().Name", self.ps)
        self.assertIn('"-d Ubuntu --"', self.ps)  # the exact text it swaps for -d $Distro
        self.assertIn("-d Ubuntu --", XML.read_text(encoding="ascii"))
        self.assertNotRegex(self.ps, re.compile(r"-RunLevel\s+Highest|-Password|Set-ExecutionPolicy", re.I))

    def test_trigger_delay_uses_item_method(self):
        # $trigger["Delay", $ns] fails on Windows PowerShell 5.1; the namespaced lookup goes
        # through XmlElement.Item(localName, namespaceURI) instead.
        self.assertIn('$trigger.InsertBefore($tUser, $trigger.Item("Delay", $ns))', self.ps)
        self.assertNotIn('$trigger["Delay"', self.ps)


if __name__ == "__main__":
    unittest.main()
