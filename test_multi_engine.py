import unittest,tempfile,zipfile,json
from pathlib import Path
from unittest.mock import patch
import multi_engine as m
class Tests(unittest.TestCase):
    def test_bad_paths(self):
        for name in ('../weights.gguf','C:/a','/etc/test','CON.txt','a/../../b'):
            with self.assertRaises(ValueError):m._safe_relative(name)
    def test_cuda_pair(self):
        data={'assets':[{'name':'llama-b1-bin-win-cuda-13.0-x64.zip'},{'name':'cudart-llama-bin-win-cuda-13.0-x64.zip'}]}
        self.assertEqual(len(m.choose_assets(data)),2)
    def test_choice(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'choice.json';row={'engine':'colibri-vulkan','profile':['auto-tier',8192]}
            m.write_choice(p,'key',row);self.assertEqual(m.read_choice(p,'key'),row)
            m.write_choice(p,'key',None);self.assertIsNone(m.read_choice(p,'key'))
    def test_cleanup_owned_only(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)/m.MANAGED;base.mkdir();a=base/'llama-cuda';b=base/'colibri-vulkan';a.mkdir();b.mkdir()
            (a/m.MARKER).write_text(json.dumps({'kind':'llama-cuda','repo':m.LLAMA_REPO}))
            (b/'user.txt').write_text('keep');m.cleanup(d,None,lambda _:None)
            self.assertFalse(a.exists());self.assertTrue(b.exists())
    def test_archive(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'bad.zip'
            with zipfile.ZipFile(p,'w') as z:z.writestr('../outside','no')
            with self.assertRaises(ValueError):m._unzip(p,Path(d)/'dest')
if __name__=='__main__':unittest.main()
