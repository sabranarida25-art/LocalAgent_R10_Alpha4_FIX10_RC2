"""Offline audit of the actual vendored configuration and parser implementations.
This does not replace searx_smoke.py (actual SearXNG + Waitress on Windows).
"""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tomllib
import types
import unittest
from unittest.mock import patch, Mock
import zipfile
import yaml

ROOT=Path(__file__).resolve().parent
VENDOR=ROOT/'vendor'/'searxng_native'

class StrictYAML(yaml.SafeLoader):
    pass

def unique_mapping(loader,node,deep=False):
    loader.flatten_mapping(node)
    result={}
    for key_node,value_node in node.value:
        key=loader.construct_object(key_node,deep=deep)
        if key in result:
            raise ValueError(f'Duplicate YAML key {key!r} at line {key_node.start_mark.line+1}')
        result[key]=loader.construct_object(value_node,deep=deep)
    return result

StrictYAML.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,unique_mapping)

def load_source(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class Audit(unittest.TestCase):
    def test_all_project_syntax_and_vendor_integrity(self):
        files=list(ROOT.glob('*.py'))+list((ROOT/'vendor').rglob('*.py'))
        for p in files:
            with self.subTest(path=str(p.relative_to(ROOT))):
                ast.parse(p.read_text(encoding='utf-8-sig'),filename=str(p),feature_version=(3,12))
        manifest=json.loads((ROOT/'vendor_manifest.json').read_text(encoding='utf-8'))
        archive=ROOT/'vendor_sources.zip'
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(),manifest['archive_sha256'])
        with zipfile.ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()),set(manifest['files']))
            self.assertEqual(len(set(n.casefold() for n in z.namelist())),len(z.namelist()),'Windows filename collision')
            for name,digest in manifest['files'].items():
                self.assertEqual(hashlib.sha256((ROOT/'vendor'/name).read_bytes()).hexdigest(),digest,name)
        print(f'Audited Python 3.12 syntax: {len(files)} files; verified vendor: {len(manifest["files"])} files')

    def test_all_toml_json_and_yaml(self):
        paths=list((ROOT/'vendor').rglob('*.toml'))
        for p in paths:
            with p.open('rb') as f:tomllib.load(f)
        js=list((ROOT/'vendor').rglob('*.json'))
        for p in js:json.loads(p.read_text(encoding='utf-8-sig'))
        ys=list(VENDOR.rglob('*.yml'))+list(VENDOR.rglob('*.yaml'))+list((ROOT/'.github').rglob('*.yml'))
        for p in ys:yaml.load(p.read_text(encoding='utf-8-sig'),Loader=StrictYAML)
        print(f'Parsed configs: {len(paths)} TOML, {len(js)} JSON, {len(ys)} YAML')

    def test_real_settings_merge(self):
        # Load the real pure-Python settings loader independently of webapp dependencies.
        package=types.ModuleType('searx');package.__path__=[str(VENDOR/'searx')]
        with patch.dict(sys.modules,{'searx':package}):
            exceptions=load_source('searx.exceptions',VENDOR/'searx'/'exceptions.py')
            with patch.dict(sys.modules,{'searx.exceptions':exceptions}):
                loader=load_source('searx.settings_loader',VENDOR/'searx'/'settings_loader.py')
                defaults=loader.load_yaml(VENDOR/'searx'/'settings.yml')
                custom=loader.load_yaml(VENDOR/'settings.yml')
                self.assertTrue(loader.is_use_default_settings(custom))
                merged=loader.update_settings(defaults,custom)
        expected={'google','bing','duckduckgo','brave','mojeek','startpage','wolframalpha'}
        enabled={e['name'] for e in merged['engines'] if not e.get('disabled') and not e.get('inactive')}
        self.assertEqual(enabled,expected)
        for e in merged['engines']:
            self.assertTrue((VENDOR/'searx'/'engines'/(e['engine']+'.py')).is_file())
        self.assertIn('json',merged['search']['formats'])
        self.assertFalse(merged['server']['limiter'])
        self.assertFalse(merged['server']['public_instance'])
        self.assertFalse(merged['valkey']['url'])
        self.assertNotIn('searx.plugins.tracker_url_remover.SXNGPlugin',merged['plugins'])
        self.assertEqual(next(e['engine'] for e in merged['engines'] if e['name']=='wolframalpha'),'wolframalpha_noapi')

    def test_actual_wolfram_parser_and_token_cache_fixture(self):
        # Run the actual vendored Wolfram engine functions with a local synthetic
        # upstream response. Only the HTTP/cache dependencies are substituted.
        network=types.ModuleType('searx.network');network.get=Mock(return_value=Mock(json=lambda:{'code':'fixture-token'}))
        class Cache:
            def __init__(self,*_):self.values={}
            def get(self,key):return self.values.get(key)
            def set(self,key,value,expire):self.values[key]=value
        enginelib=types.ModuleType('searx.enginelib');enginelib.EngineCache=Cache
        with patch.dict(sys.modules,{'searx.network':network,'searx.enginelib':enginelib}):
            engine=load_source('test_wolfram',VENDOR/'searx'/'engines'/'wolframalpha_noapi.py')
            engine.init({'name':'wolframalpha'})
            a=engine.request('2+2',{'headers':{}});b=engine.request('3+3',{'headers':{}})
            self.assertIn('fixture-token',a['url']);self.assertIn('fixture-token',b['url'])
            network.get.assert_called_once()
            payload={'queryresult':{'success':True,'pods':[{'id':'Input','title':'Input','subpods':[{'plaintext':'2+2'}]},{'id':'Result','title':'Result','primary':True,'subpods':[{'plaintext':'4'}]}]}}
            response=Mock(text=json.dumps(payload),request=Mock(headers={'Referer':a['headers']['Referer']}))
            rows=engine.response(response)
            self.assertTrue(any(r.get('content')=='Result: 4' for r in rows))
            self.assertTrue(any(r.get('url','').startswith('https://www.wolframalpha.com/') for r in rows))
            response.text=json.dumps({'queryresult':{'success':False}})
            self.assertEqual(engine.response(response),[])

if __name__=='__main__':unittest.main()
