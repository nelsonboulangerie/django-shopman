# alvos.py: testes que importam os módulos que o PR mexe (os que só a fila roda). Roda na raiz do checkout do PR.
import subprocess,re,sys,pathlib
base=sys.argv[1] if len(sys.argv)>1 else 'origin/main'
git=lambda *a: subprocess.run(['git',*a],capture_output=True,text=True).stdout.split('\n')
mex=[f for f in git('diff','--name-only','--diff-filter=AM',f'{base}...HEAD') if f.startswith('shopman/') and f.endswith('.py')]
out={f for f in mex if '/tests/' in f and pathlib.Path(f).name.startswith('test_')}
pats=[]
for f in mex:
    if '/tests/' in f or '/migrations/' in f: continue
    p=f[:-3].split('/'); p=p[:-1] if p[-1]=='__init__' else p
    pats.append(re.compile(r'%s\.%s\b|from %s import [^\n]*\b%s\b|from %s import \([^)]*\b%s\b'%(re.escape('.'.join(p[:-1])),p[-1],re.escape('.'.join(p[:-1])),p[-1],re.escape('.'.join(p[:-1])),p[-1])))
for t in pathlib.Path('shopman').glob('**/tests/**/test_*.py'):
    s=t.read_text()
    if any(x.search(s) for x in pats): out.add(str(t))
print('\n'.join(sorted(out)))
