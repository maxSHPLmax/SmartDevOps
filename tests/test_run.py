import support  # noqa: F401
import unittest

from smartdevops import run


class FakeExec:
    def __init__(self, out=b"hello\n", rc=0):
        self.calls = []
        self.out, self.rc = out, rc

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        return self.rc, self.out, b""


ALLOWED = {
    "uptime": run.Spec(("/usr/bin/uptime",)),
    "show": run.Spec(("/usr/bin/systemctl", "show"), extra=(r"[a-z0-9@._-]+\.service",), max_extra=1),
    "relative": run.Spec(("uptime",)),
}


class RunTests(unittest.TestCase):
    def test_every_allow_list_entry_is_absolute(self):
        for name, spec in run.ALLOWED.items():
            self.assertTrue(spec.argv[0].startswith("/"), name)

    def test_unknown_command_refused(self):
        fake = FakeExec()
        r = run.Runner(ALLOWED, fake)
        with self.assertRaises(run.CommandNotAllowed):
            r.run("rm")
        self.assertEqual(fake.calls, [])

    def test_runs_argv_list_without_shell(self):
        fake = FakeExec()
        res = run.Runner(ALLOWED, fake).run("uptime")
        self.assertEqual(fake.calls[0][0], ["/usr/bin/uptime"])
        self.assertIsInstance(fake.calls[0][0], list)
        self.assertEqual(res.stdout, "hello\n")

    def test_extra_arguments_must_match(self):
        fake = FakeExec()
        r = run.Runner(ALLOWED, fake)
        r.run("show", ["ebusd.service"])
        for bad in (["x; rm -rf /"], ["a.service", "b.service"], ["--property=Environment"], ["$(id).service"]):
            with self.assertRaises(run.CommandNotAllowed, msg=bad):
                r.run("show", bad)
        with self.assertRaises(run.CommandNotAllowed):
            r.run("uptime", ["-p"])
        self.assertEqual(len(fake.calls), 1)

    def test_relative_executable_refused(self):
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner(ALLOWED, FakeExec()).run("relative")

    def test_output_is_capped(self):
        res = run.Runner(ALLOWED, FakeExec(out=b"x" * (run.MAX_OUTPUT + 10))).run("uptime")
        self.assertTrue(res.truncated)
        self.assertEqual(len(res.stdout), run.MAX_OUTPUT)

    def test_default_exec_uses_no_shell(self):
        import inspect
        src = inspect.getsource(run._default_exec)
        self.assertIn("shell=False", src)
        self.assertNotIn("shell=True", inspect.getsource(run))


if __name__ == "__main__":
    unittest.main()
