"""Unified TEA V2 launcher. Preview unless --live is explicit."""
import argparse,json,os,sys,zipfile
from pathlib import Path
from runtime_next.__main__ import main

def launch():
    os.chdir(Path(__file__).resolve().parent)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--live',action='store_true')
    p.add_argument('--resume',action='store_true')
    p.add_argument('--profile',default='flash38')
    p.add_argument('--max-cny',type=float)
    p.add_argument('--max-total-tokens',type=int,default=18000000)
    p.add_argument('--max-requests',type=int,default=1250)
    p.add_argument('--max-new',type=int)
    p.add_argument('--out',type=Path,default=Path('eval-runs/local/v2-first'))
    a=p.parse_args()
    opts=['--panel','unified']
    if not a.live:return main(opts)
    if not a.max_cny:p.error('Set --max-cny for live runs')
    root=a.out
    opts+=['--live','--profile',a.profile,'--out',str(root),'--max-cny',str(a.max_cny),
           '--max-total-tokens',str(a.max_total_tokens),'--max-requests',str(a.max_requests)]
    if a.resume:opts.append('--resume')
    if a.max_new is not None:opts+=['--max-new',str(a.max_new)]
    status=main(opts)
    main(['--audit',str(root)])
    record=json.loads((root/'status.json').read_text('utf8'))
    if record['reason']=='complete' and not record['inflight']:
        dest=root.parent/(root.name+'-results.zip')
        with zipfile.ZipFile(dest,'x',zipfile.ZIP_DEFLATED) as z:
            for name in ['manifest.json','status.json','summary.json','limits.jsonl']:
                z.write(root/name,name)
            for f in sorted((root/'rows').glob('*.json')):
                z.write(f,'rows/'+f.name)
        print('Private results:',dest)
    else:print('Paused:',record['reason'])
    return status
if __name__=='__main__':sys.exit(launch())
