"""Validate the source tree before compiling the Windows bundle."""
from pathlib import Path
import sys
from build_info import BUILD_ID

ROOT = Path(__file__).resolve().parent
from restore_vendor import restore
restore(ROOT)
REQUIRED = (
    'build-vulkan.ps1', 'engine_build_smoke.py', 'assemble_engine_source.py', 'engine-source-source-manifest.json', 'engine-source-localagent-vulkan-moe-fix.patch', '.github/workflows/build-exe.yml', 'restore_vendor.py', 'vendor_manifest.json', 'hybrid_search.py', 'searx_runtime.py', 'searx_worker.py', 'prepare_searx.py', 'searx_smoke.py', 'test_searx_native.py', 'test_audit.py', 'test_gpu_settings.py', 'test_gpu2_regression.py', 'build_ci.py','tune_pro.py','strata_adapter.py','test_final.py','multi_engine.py', 'test_multi_engine.py', 'llm_optimizer.py', 'test_moe_optimizer.py', 'mathjax-tex-svg.js', 'MATHJAX-LICENSE.txt', 'test_hybrid_search.py', 'winjob.py', 'vendor/third_party_licenses/V-Agent-LICENSE.txt', 'vendor/searxng_native/searx/webapp.py', 'vendor/searxng_native/settings.yml', 'vendor/searxng_native/requirements-windows.txt', 'vendor/searxng_native/limiter.toml', 'amd_sensors.py', 'microphone.py', 'speech_output.py', 'neural_voice.py', 'test_speech_output.py', 'web_ui.py', 'local-agent-pro.html', 'test_web_bridge.py',
    'multiagent.py', 'test_multiagent.py', 'test_agent_flags.py', 'test_intelligent.py', 'test_search_repair.py', 'test_browser_consent.py', 'test_audio.py', 'test_fast_search.py', 'test_multi_search.py', 'test_autonomy.py', 'desktop_control.py', 'test_desktop_control.py', 'engine_bundle.py', 'prepare_engines.py', 'test_engine_bundle.py', 'build_info.py', 'app.py', 'agent.py', 'browser.py', 'browser_guard.py', 'test_browser_guard.py', 'test_sequential.py', 'downloader.py', 'ingest.py',
    'llm_server.py', 'memory.py', 'paths.py', 'sites_config.py', 'verifier.py',
    'telemetry.py', 'aida_bridge.py', 'requirements.txt',
    'model_catalog.py', 'model_status.py', 'test_model_status.py', 'test_model_router.py', 'test_reasoning.py', 'browser_research.py', 'test_visual_research.py', 'test_collab.py', 'test_browser_lifecycle.py', 'music_engine.py', 'audio_runtime.py', 'audio_worker.py', 'prepare_audio.py', 'selftest.py', 'build.bat', 'README.md', 'check_project.py',
)
import json
REQUIRED += tuple(part['name'] for part in json.loads((ROOT/'vendor_manifest.json').read_text(encoding='utf8'))['parts'])
missing = [name for name in REQUIRED if not (ROOT / name).is_file()]
if missing:
    print('Missing source files (preserve directory structure):', file=sys.stderr)
    for name in missing:
        print('  ' + name, file=sys.stderr)
    sys.exit(1)
print(f"OK: {len(REQUIRED)} required project files.")
from assemble_engine_source import assemble
assemble()

# Catch incompatible source combinations before packaging.
for name,marker in {'app.py':'from web_ui import WebUI','telemetry.py':'from amd_sensors import AMDReader','local-agent-pro.html':BUILD_ID}.items():
    if marker not in (ROOT/name).read_text(encoding='utf-8'):
        sys.exit(f'Несовместимый исходник: {name}')
if 'from sensor_engine' in (ROOT/'telemetry.py').read_text(encoding='utf-8'):
    sys.exit('Старый модуль датчиков обнаружен')
print('Build: '+BUILD_ID)

# Parse every bundled TOML before installing dependencies or launching the worker.
import tomllib
for path in (ROOT / 'vendor' / 'searxng_native').rglob('*.toml'):
    try:
        with path.open('rb') as f:
            tomllib.load(f)
    except (OSError, ValueError) as exc:
        sys.exit(f'Invalid TOML: {path.relative_to(ROOT)}: {exc}')
print('All native SearXNG TOML files valid.')

# Exercise the exact bundled limiter schema/merge code without importing the
# SearXNG webapp or its third-party dependencies.
import importlib.util
import json
root = ROOT / 'vendor' / 'searxng_native'
spec = importlib.util.spec_from_file_location('localagent_limiter_schema', root/'searx'/'botdetection'/'config.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
merged = module.Config.from_toml(root/'searx'/'limiter.toml', root/'limiter.toml', {})
assert '127.0.0.1' in merged.get('botdetection.ip_lists.pass_ip')
assert not merged.get('botdetection.ip_limit.link_token')
for path in (root/'searx'/'data').glob('*.json'):
    json.loads(path.read_text(encoding='utf-8'))
print('Native limiter schema and JSON data validated.')
