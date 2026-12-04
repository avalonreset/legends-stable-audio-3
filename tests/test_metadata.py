import json
import re
import unittest
from pathlib import Path

import legends_sa3
from legends_sa3.hf_download import MODEL_SPECS
from legends_sa3.hosted import CONSERVATIVE_REFERENCE_CREDITS, PUBLISHED_REFERENCE_CREDITS
from legends_sa3.lora_studio import UNDERFIT_COMMIT

ROOT = Path(__file__).resolve().parents[1]


class MetadataTests(unittest.TestCase):
    def test_package_version_matches_pyproject(self):
        version_line = next(
            line
            for line in (ROOT / "pyproject.toml").read_text(encoding="utf-8").splitlines()
            if line.startswith("version = ")
        )
        pyproject_version = version_line.split('"')[1]

        self.assertEqual(legends_sa3.__version__, pyproject_version)

    def test_pyproject_allows_huggingface_hub_2x(self):
        pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('download = ["huggingface_hub>=0.23,<3"]', pyproject_text)
        self.assertIn('"huggingface_hub>=0.23,<3"', pyproject_text)
        self.assertNotIn("huggingface_hub>=0.23,<2", pyproject_text)

    def test_routes_json_matches_code_constants_and_docs_mcp(self):
        routes = json.loads((ROOT / "routes.json").read_text(encoding="utf-8"))
        self.assertEqual(routes["schema"], "legends.routes/v1")
        self.assertEqual(routes["module"], "legends-stable-audio-3")
        self.assertEqual(routes["version"], legends_sa3.__version__)
        self.assertFalse(routes["ambient_mcp"])
        self.assertEqual(
            routes["pricing_model"]["hosted_large_published_credits"],
            PUBLISHED_REFERENCE_CREDITS,
        )
        self.assertEqual(
            routes["pricing_model"]["hosted_large_live_verified_credits"],
            PUBLISHED_REFERENCE_CREDITS,
        )
        self.assertEqual(
            routes["pricing_model"]["hosted_large_conservative_credits"],
            CONSERVATIVE_REFERENCE_CREDITS,
        )
        self.assertEqual(routes["lora_studio"]["pinned_commit"], UNDERFIT_COMMIT)
        route_models = {entry["key"]: entry["revision"] for entry in routes["local_models"]}
        self.assertEqual(
            route_models,
            {key: spec.revision for key, spec in MODEL_SPECS.items()},
        )
        mcp_urls = [item["url"] for item in routes["adjacent_reference_surfaces"]]
        self.assertIn("https://docs.stability.ai/mcp", mcp_urls)
        self.assertGreaterEqual(len(routes["routes"]), 18)

    def test_router_pin_gitattributes_and_evergreen_readme(self):
        pin = (ROOT / ".legends-router-pin").read_text(encoding="utf-8").strip()
        self.assertEqual(pin, "ff90a8bd234866f4dadd93405d58e67fa3ab82d7")
        gitattributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("* text=auto eol=lf", gitattributes)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Agent setup (via `cto-legends`)", readme)
        self.assertIsNone(re.search(r"\bv0\.\d+\.\d+\b", readme))
        self.assertNotIn("\u2014", readme)
        self.assertNotIn("\u2013", readme)

    def test_ci_matrix_includes_python_313_and_uv_lock_pins_hf_hub_2x(self):
        ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('"3.13"', ci_text)
        lock_text = (ROOT / "uv.lock").read_text(encoding="utf-8")
        self.assertRegex(lock_text, r'name = "huggingface-hub"\nversion = "2\.')


if __name__ == "__main__":
    unittest.main()
