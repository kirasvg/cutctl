"""Small dependency-free PEP 517 backend for this single pure-Python distribution.

Explicit files only: no personal footage/projects, helper binaries, caches or collab.
The version comes from pyproject.toml so the two can never disagree.
"""
import base64
import csv
import hashlib
import io
from pathlib import Path
import re
import tarfile
import zipfile

ROOT=Path(__file__).resolve().parent
_PROJECT=(ROOT/'pyproject.toml').read_text()
NAME=re.search(r'(?m)^name = "([^"]+)"',_PROJECT).group(1)
VERSION=re.search(r'(?m)^version = "([^"]+)"',_PROJECT).group(1)
DIST=NAME+'-'+VERSION;INFO=DIST+'.dist-info'
URL='https://github.com/kirasvg/cutctl'
CLASSIFIERS=('Development Status :: 3 - Alpha','Environment :: Console','Intended Audience :: Developers',
             'License :: OSI Approved :: Apache Software License','Operating System :: MacOS',
             'Operating System :: POSIX :: Linux','Programming Language :: Python :: 3',
             'Topic :: Multimedia :: Video :: Non-Linear Editor','Topic :: Multimedia :: Sound/Audio')


def assets():
    patterns=['web/*.html','guides/*.md','profiles/*.json','styles/*.json','gfx/*.json','schemas/*.schema.json','fonts/*.ttf','fonts/*.txt','fonts/hershey/*',
              'protocol/*.md','protocol/fixtures/*.json','protocol/fixtures/asr/*','protocol/fixtures/native/*','recipes/*.md','sounds/README.md','sounds/*/*.ogg','sounds/*/License.txt','sounds/*/pack.json','tools/*.swift','tools/blender_overlay.py','tools/check_oep_spec.py','tools/check_asr.py','tools/compare_asr.py','tools/compose_tracks.py','tools/index_observations.py','tools/find_worker.py','tools/check_public_tree.py','tools/public-tree-policy.json','bench/tasks/*.json','vendor/gl-transitions/*','vendor/openfilm/*',
              'requirements/visual-search-macos-arm64-py312.txt','examples/first-cut.*.json','examples/demo.*.json']
    found={ROOT/'AGENTS.md',ROOT/'README.md',ROOT/'studio',ROOT/'THIRD_PARTY_NOTICES.md'}
    if (ROOT/'LICENSE').is_file():
        found.add(ROOT/'LICENSE')
    for pattern in patterns:found.update(p for p in ROOT.glob(pattern) if p.is_file())
    for path in sorted(found):
        if ROOT not in path.resolve().parents:raise ValueError('Package asset escapes source tree: '+str(path))
        yield path


def files():
    yield ROOT/'packaging_root/__init__.py','studio_runtime/__init__.py'
    for p in sorted((ROOT/'lib').glob('*.py')):yield p,'studio_runtime/lib/'+p.name
    for p in sorted((ROOT/'lib'/'tests').glob('*.py')):yield p,'studio_runtime/lib/tests/'+p.name  # `cutctl selftest` from a wheel
    for p in assets():yield p,'studio_runtime/'+p.relative_to(ROOT).as_posix()


def metadata():
    head=[f'Metadata-Version: 2.1',f'Name: {NAME}',f'Version: {VERSION}',
          'Summary: Local video editing engine and MCP server for AI agents; renders the video itself',
          'License: Apache-2.0',
          'Keywords: video-editing,mcp,ffmpeg,davinci-resolve,opentimelineio,agents',
          f'Home-page: {URL}',f'Project-URL: Source, {URL}',f'Project-URL: Issues, {URL}/issues',
          f'Project-URL: Changelog, {URL}/blob/main/CHANGELOG.md',
          'Requires-Python: >=3.9','Requires-Dist: numpy>=1.23','Requires-Dist: Pillow>=9',
          *('Classifier: '+c for c in CLASSIFIERS),'Description-Content-Type: text/markdown']
    return '\n'.join(head)+'\n\n'+pypi_readme((ROOT/'README.md').read_text())


def pypi_readme(text):
    """PyPI has no repository files, so point relative links and images at GitHub."""
    def absolute(match):
        bang, label, target = match.groups()
        if re.match(r'[a-z][a-z0-9+.-]*:|#|/', target):
            return match.group(0)
        base = 'https://raw.githubusercontent.com/kirasvg/cutctl/main/' if bang else URL + '/blob/main/'
        return f'{bang}[{label}]({base}{target})'
    return re.sub(r'(!?)\[([^\]]*)\]\(([^)\s]+)\)', absolute, text)


def meta_files():
    return {INFO+'/METADATA':metadata().encode(),INFO+'/WHEEL':b'Wheel-Version: 1.0\nGenerator: studio-local-backend\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
            INFO+'/entry_points.txt':b'[console_scripts]\ncutctl = studio_runtime:main\nzoetro = studio_runtime:main\nstudio = studio_runtime:main\n'}


def get_requires_for_build_wheel(config_settings=None):return []
def get_requires_for_build_sdist(config_settings=None):return []


def prepare_metadata_for_build_wheel(metadata_directory,config_settings=None):
    root=Path(metadata_directory);(root/INFO).mkdir(parents=True,exist_ok=True)
    for name,raw in meta_files().items():(root/name).write_bytes(raw)
    return INFO


def build_wheel(wheel_directory,config_settings=None,metadata_directory=None):
    directory=Path(wheel_directory);directory.mkdir(parents=True,exist_ok=True);name=DIST+'-py3-none-any.whl';records=[]
    with zipfile.ZipFile(directory/name,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        def write_member(target,raw):
            entry=zipfile.ZipInfo(target,date_time=(2026,1,1,0,0,0))
            entry.compress_type=zipfile.ZIP_DEFLATED
            entry.external_attr=(0o755 if target.endswith("/studio") else 0o644)<<16
            archive.writestr(entry,raw)

        contents={name:path.read_bytes() for path,name in files()};contents.update(meta_files())
        for target,raw in sorted(contents.items()):
            write_member(target,raw)
            digest=base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b'=').decode()
            records.append([target,'sha256='+digest,str(len(raw))])
        record=INFO+'/RECORD';records.append([record,'','']);stream=io.StringIO();csv.writer(stream,lineterminator='\n').writerows(records)
        write_member(record,stream.getvalue())
    return name


def build_sdist(sdist_directory,config_settings=None):
    directory=Path(sdist_directory);directory.mkdir(parents=True,exist_ok=True);name=DIST+'.tar.gz'
    source={p for p,_ in files()}|{ROOT/'build_backend.py',ROOT/'pyproject.toml'}
    source.update(ROOT/name for name in ('evals/golden.json','tools/hooks/pre-commit','CLAUDE.md','GEMINI.md','.gitignore','CHANGELOG.md','STABILITY.md','SECURITY.md','CONTRIBUTING.md','CODE_OF_CONDUCT.md','server.json','mcpb/manifest.json','tools/build_mcpb.py','recipes/README.md'))
    generated_examples=('README.md','first-cut.brief.json','first-cut.concept.json','first-cut.edit.json','demo.brief.json','demo.concept.json','demo.edit.json')
    for name_example in generated_examples:
        example=ROOT/'examples'/name_example
        if example.is_file():
            if ROOT not in example.resolve().parents:
                raise ValueError('Generated example escapes source tree: '+str(example))
            source.add(example)
    with tarfile.open(directory/name,'w:gz') as archive:
        for p in sorted(source):archive.add(p,arcname=DIST+'/'+p.relative_to(ROOT).as_posix(),recursive=False)
        info=metadata().encode()  # PEP 517 tools refuse an sdist without PKG-INFO
        entry=tarfile.TarInfo(DIST+'/PKG-INFO');entry.size=len(info);entry.mode=0o644;entry.mtime=1767225600
        archive.addfile(entry,io.BytesIO(info))
    return name
