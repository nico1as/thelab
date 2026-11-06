#!/usr/bin/env python3
"""Reproduce scorer audit without changing the audited project.

Uses only the standard library. Imports are compiled in memory (no pycache),
and the original tests' relative-path writes occur inside a temporary directory.
Does not execute greedy_agent.py. All tested inputs and outputs are tiny.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest


def main():
    default_project = Path(__file__).resolve().parents[2] / "data/projects/2ce2bf073b6b41ef"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, default=default_project)
    project = parser.parse_args().project.resolve()
    scorer = types.ModuleType("scorer")
    scorer.__file__ = str(project / "scorer.py")
    exec(compile((project / "scorer.py").read_text(), scorer.__file__, "exec"), scorer.__dict__)
    sys.modules["scorer"] = scorer
    original_cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="thelab-ghash-audit-") as directory:
        os.chdir(directory)
        try:
            namespace = {"__name__": "audit_tests"}
            test_path = project / "test_scorer.py"
            exec(compile(test_path.read_text(), str(test_path), "exec"), namespace)
            tests = unittest.defaultTestLoader.loadTestsFromTestCase(namespace["TestScorer"])
            result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(tests)
            print(json.dumps({"original_tests": result.testsRun, "passed": result.wasSuccessful()}))

            # Same small input as the original test fixture.
            Path("input").write_text("100 10 1 1\n100 10\ngift1 100 10 10 10\n")
            cases = {
                "unknown_action": "1\nGarbage 1\n",
                "wrong_count": "0\nLoadCarrots 1\n",
                "negative_carrots": "1\nLoadCarrots -1\n",
                "zero_float": "1\nFloat 0\n",
                "negative_acceleration": "2\nLoadCarrots 1\nAccRight -10\n",
                "invalid_distance_load_test": "3\nAccRight 10\nFloat 2\nLoadGift gift1\n",
            }
            for name, submission in cases.items():
                Path("submission").write_text(submission)
                record = {"case": name, "submission": submission}
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        score = scorer.calculate_score("input", "submission")
                    record.update(accepted=True, score=score)
                except Exception as error:
                    record.update(accepted=False, error_type=type(error).__name__, error=str(error))
                print(json.dumps(record))

            # Official World Finals 2022 sample, statement expected score = 16.
            sample_input = project / "google-hashcode-archive/archive/2022/final/hashcode_2022_final_round.in/a_an_example.in.txt"
            Path("official_sample.out").write_text(
                "23\nLoadCarrots 10\nLoadGift Olivia\nLoadGift Liam\nAccRight 4\nFloat 1\n"
                "DeliverGift Olivia\nAccUp 2\nFloat 1\nDeliverGift Liam\nAccLeft 8\nFloat 1\n"
                "AccDown 4\nFloat 1\nLoadGift Bob\nAccRight 4\nFloat 1\nAccDown 6\nFloat 1\n"
                "AccDown 6\nFloat 1\nAccDown 6\nFloat 4\nDeliverGift Bob\n"
            )
            with contextlib.redirect_stdout(io.StringIO()):
                score = scorer.calculate_score(sample_input, "official_sample.out")
            print(json.dumps({"official_sample_score": score, "expected_score": 16}))
            print("Specification reference: problem_statement.txt:271-297 requires 1 <= t <= T for Float.")
        finally:
            os.chdir(original_cwd)


if __name__ == "__main__":
    main()
