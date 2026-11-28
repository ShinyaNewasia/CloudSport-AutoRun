"""Exercise the actual pre-start gate without accounts, dependencies or networking."""
import ast
from contextlib import redirect_stdout
import io
from pathlib import Path
from types import SimpleNamespace
import unittest


class CadenceGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text())
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                      and n.name == 'validate_generated_route')
        namespace = {'build_manage_list': lambda *args: []}
        exec(compile(ast.Module(body=[method], type_ignores=[]), 'main.py', 'exec'), namespace)
        cls.gate = staticmethod(namespace['validate_generated_route'])

    def run_gate(self, cadence=138.5, low_offset=0, high_offset=0):
        run = SimpleNamespace(task_points=[], raMinDislikes=0, distance_cap_m=3000,
            raSingleMileageMin=2, server_min_mileage_km=2, upload_batch_size=61,
            server_cadence_min=50, server_cadence_max=280,
            local_cadence_min_offset=low_offset, local_cadence_max_offset=high_offset,
            raCadenceMin=50+low_offset, raCadenceMax=280+high_offset)
        task = {'metadata': {'coordinate_system': 'GCJ-02'},
                'data': {'pointsList': [], 'recordMileage': 2.1, 'recodeCadence': cadence}}
        with redirect_stdout(io.StringIO()):
            self.gate(run, task)

    def test_recorded_cadence_passes_original_server_range(self):
        self.run_gate()

    def test_old_offsets_reproduce_failure_and_explain_ranges(self):
        with self.assertRaisesRegex(ValueError, '138.50.*50～280.*80～130'):
            self.run_gate(low_offset=30, high_offset=-150)

    def test_server_limit_is_still_enforced(self):
        with self.assertRaisesRegex(ValueError, '生成步频不在任务允许范围'):
            self.run_gate(cadence=300)


if __name__ == '__main__':
    unittest.main()
