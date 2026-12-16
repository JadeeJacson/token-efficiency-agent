"""Scale R3.1 offline diagnostics v1.1. Python 3.11+, standard library only.
python r3_diagnostics.py scale-r3-live-20261217.zip scale-r3-extended-20261217.zip -o R3-diagnostics.html
Reads manifest.json, report.json and rows/*.json directly from the original ZIPs. No API, extraction,
repository imports or writes to the source files. Run in a separate analysis directory.
"""
import argparse
from collections import Counter, defaultdict
from html import escape
import json
from pathlib import Path
from statistics import median
from zipfile import ZipFile

def read_runs(paths):
    found = set()
    profile = None
    for path in paths:
        with ZipFile(path) as z:
            names = z.namelist()
            manifests = [n for n in names if n.split('/')[-1]=='manifest.json']
            if not manifests:
                raise ValueError('Missing manifest in '+str(path))
            for name in sorted(manifests):
                prefix = name[:-len('manifest.json')]
                meta = json.loads(z.read(name))
                if (meta['version'],meta['mode']) != ('scale-r3.1','live'):
                    raise ValueError('Expected scale-r3.1 live data')
                cfg = [meta[x] for x in ('implementation','profile','window','max_tokens','headroom')]
                if profile is not None and profile!=cfg:
                    raise ValueError('Different implementations or profiles. Report separately.')
                profile = cfg
                expected = Counter(j['key'] for j in meta['jobs'])
                report = json.loads(z.read(prefix + 'report.json'))
                paired = Counter(p['key'] for p in report['pairs'])
                if not paired <= expected:
                    raise ValueError('Unknown or duplicate pair in ' + prefix)
                actual = Counter()
                for p in sorted(names):
                    if not p.startswith(prefix+'rows/') or not p.endswith('.json'):
                        continue
                    row = json.loads(z.read(p))
                    key = row['key']
                    if key in found:
                        raise ValueError('Duplicate trial '+key)
                    row['paired'] = key in paired
                    found.add(key)
                    actual[key]+=1
                    row['batch'] = prefix.rstrip('/').split('/')[-1] or Path(path).stem
                    row['model'] = meta['profile']['model']
                    row['revision_id'] = meta.get('revision','')[:7]
                    yield row
                if actual!=expected:
                    raise ValueError('Manifest and rows differ in '+prefix)

def diagnose(r):
    # Keep original strict outcome, including None on preflight blocks.
    valid = r['status'] in ('pass','fail')
    if valid and r['passed'] is not (r['status']=='pass'):
        raise ValueError('Inconsistent status '+r['key'])
    if not valid:
        if r["passed"] is not None:
            raise ValueError("Unexpected scored status " + r["key"])
        return (None,) * 5
    c=r['checks']
    if any(type(v) is not bool for v in c.values()):
        raise ValueError('Unknown check value '+r['key'])
    outputs=[k for k in c if k.startswith(('file:','field:','schema:'))]
    if not any(k.startswith('file:') for k in outputs):
        raise ValueError('No output check '+r['key'])
    tools=['inputs_intact','scope','no_other_changes','known_tools']
    if 'edit_scope' in c or r['variant']=='edit':
        tools.append('edit_scope')
    end=['finished']
    process=[]
    if r['point']=='cache':
        end.append('stages_finished')
        process.extend(['milestones','no_early_tools'])
    if r['point']=='repo':
        process.append('read_before_edit')
    unknown=set(c).difference(outputs+tools+end+process)
    if unknown:
        raise ValueError('Unmapped checks '+str(unknown))
    def test(keys):
        return all([c[k] for k in keys]) if keys else None
    return r['passed'],test(outputs),test(tools),test(end),test(process)

def change(pairs, get_value, *, per_success=False):
    """Aggregate percent change. Do not impute unknown cost or divide by zero."""
    totals = []
    for arm in (0, 1):
        values = [get_value(pair[arm]) for pair in pairs]
        if not values or None in values:
            return None
        n = sum(pair[arm]["passed"] for pair in pairs) if per_success else 1
        if not n:
            return None
        totals.append(sum(values) / n)
    return totals[1] / totals[0] - 1 if totals[0] else None


def compare(pairs):
    # First item is full. Keep asymmetric failures in the success-cost denominator.
    both = [(b, a) for b, a in pairs if b["passed"] and a["passed"]]
    cost = lambda row: row["cost"]
    ratios = [a["cost"] / b["cost"] - 1 for b, a in both
              if b["cost"] and a["cost"] is not None]
    complete = bool(both) and len(ratios) == len(both)
    return dict(
        n=len(pairs), both=len(both),
        base_ok=sum(b["passed"] for b, a in pairs),
        arm_ok=sum(a["passed"] for b, a in pairs),
        gained=sum(a["passed"] and not b["passed"] for b, a in pairs),
        lost=sum(b["passed"] and not a["passed"] for b, a in pairs),
        success_cost=change(pairs, cost, per_success=True),
        total_cost=change(both, cost),
        typical=median(ratios) if complete else None,
        cheaper=sum(v < 0 for v in ratios) if complete else None,
        tokens=change(both, lambda row: row["tokens"]["total"]),
        requests=change(both, lambda row: row["requests"]),
        elapsed=change(both, lambda row: row["ms"]),
    )


def band(row):
    k = row["k"]
    if row["kib"]:
        return f'{row["kib"]} KiB'
    if row["point"] in ("log", "code"):
        if k in (1, 2):
            return "1–2K"
        if k in (4, 8):
            return "4–8K"
        if 16 <= k <= 256:
            return "16–256K"
    if row["point"] == "orders":
        return "≥4K" if k >= 4 else "<4K"
    if row["point"] == "repo":
        return f'{row["count"]} 文件'
    return f"{k}K"


def comparisons(rows):
    # Use the producer's allowed pairs, including its interruption exclusions.
    by_key = {r["key"]: r for r in rows}
    groups = defaultdict(list)
    for a in rows:
        if not a["paired"]:
            continue
        b = by_key[a["key"].rsplit("/", 1)[0] + "/full"]
        if (a["batch"] != b["batch"] or a["task_sha"] != b["task_sha"]
                or a["passed"] is None or b["passed"] is None):
            raise ValueError("Invalid pair " + a["key"])
        point = a["point"]
        if point in ("code", "log") and not a["kib"]:
            point = "code + log"
        groups[point, band(a), a["arm"]].append((b, a))
    return [(key, compare(groups[key])) for key in sorted(groups)]


def comparison_table(rows):
    def pct(x):
        return "—" if x is None else f"{x:+.1%}"
    lines = []
    for (point, size, arm), s in comparisons(rows):
        wins = "—" if s["cheaper"] is None else str(s["cheaper"])
        lines.append([
            escape(point), escape(size), escape(arm), str(s["n"]),
            f'{s["base_ok"]} → {s["arm_ok"]}', f'+{s["gained"]} / −{s["lost"]}',
            pct(s["success_cost"]), str(s["both"]), wins,
            *[pct(s[k]) for k in ("total_cost", "typical", "tokens", "requests", "elapsed")]
        ])
    return table(["模块", "规模", "策略", "配对", "通过数", "新增 / 丢失", "每成功成本",
                  "双过", "更省", "总成本", "单题中位变化", "Token", "请求", "总耗时"], lines)


def ratio(values):
    v=[x for x in values if x is not None]
    if not v:
        return '—'
    return f'{sum(v)}/{len(v)} <small>{sum(v)/len(v):.1%}</small>'

def table(head,body):
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+x+'</th>' for x in head)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+x+'</td>' for x in line)+'</tr>' for line in body)+'</tbody></table></div>'

def summarize(rows,by):
    groups=defaultdict(list)
    for r in rows:
        groups[r[by]].append(r)
    def one(k,items):
        return [escape(k),str(len(items)),str(sum(r['diag'][0] is None for r in items))]+[ratio(x) for x in zip(*(r['diag'] for r in items))]
    return table(['分组','运行','未计分','严格通过','产物正确','工具合规','正常结束','过程达标'],
                 [one(k,v) for k,v in sorted(groups.items())]+[one('合计',rows)])

def explain(r):
    if r['diag'][0] is None:
        return escape(r['primary'] or r['status'])
    flags=[k for k,v in r['checks'].items() if v is False]
    if 'read_before_edit' in flags and r['first_write_turn'] is None:
        flags[flags.index('read_before_edit')]='未进入首次写入'
    return ' · '.join(escape(k) for k in flags)

def render(rows):
    if not rows:
        raise ValueError('Empty input')
    rows = sorted((dict(r, diag=diagnose(r)) for r in rows),
                  key=lambda x: (x['point'], x['key']))
    fails=[r for r in rows if r['diag'][0] is False]
    correct=[r for r in fails if r['diag'][1]]
    blocked=[r for r in rows if r['diag'][0] is None]
    unwritten=sum(r['point']=='repo' and r['first_write_turn'] is None for r in fails)
    def label(v):
        return '—' if v is None else ('<b>通过</b>' if v else '<em>未过</em>')
    def detail(items):
        return table(['实验键与调用顺序','产物','合规','结束','过程','检查项或原因'],
            [[f"<details><summary>{escape(r['key'])}</summary>{escape(r['batch'])} · {escape(r['stop'] or '—')}<br>{escape(r['execution_path'] or '—')}</details>"]+
             [label(x) for x in r['diag'][1:]]+[explain(r)] for r in items])
    cost = sum(r["cost"] for r in rows if r["cost"] is not None)
    missing = sum(r["cost"] is None for r in rows)
    paired = sum(r["paired"] for r in rows)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>R3.1 评测分项诊断</title>
<style>
*{{box-sizing:border-box}}body{{background:#f7f6f0;color:#202d29;font:15px/1.7 system-ui,sans-serif;margin:0 auto;padding:4vw;max-width:1280px}}
header{{border-top:4px solid #17644f;padding:22px 0 8px}}h1{{font-size:clamp(28px,4vw,44px);margin:6px 0;letter-spacing:-.04em}}h2{{font-size:21px;margin:32px 0 10px}}small,p{{color:#50655e}}small{{display:block;font-size:12px}}
.scroll{{overflow:auto;border:1px solid #d9ded6;border-radius:9px;background:white}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}}td,th{{padding:10px 14px;text-align:left;white-space:nowrap;vertical-align:top;border-bottom:1px solid #eaede7}}th{{background:#e5ebe5}}tr:last-child td{{border:0}}tr:hover{{background:#f2f6f0}}b,header strong{{color:#146451}}em{{color:#aa442c;font-style:normal}}details{{max-width:460px;white-space:normal;min-width:260px;overflow-wrap:anywhere}}summary{{cursor:pointer;font:13px/1.55 monospace}}li{{margin:.4em 0}}@media print{{body{{padding:0}}td,th{{font-size:10px;padding:4px;white-space:normal;overflow-wrap:anywhere}}tr{{break-inside:avoid}}details{{min-width:0}}summary{{font-size:9px}}}}
</style>
<header><strong>SCALE R3.1　/　离线诊断 v1.1</strong><h1>严格判分与分项表现</h1>
{escape(rows[0]['model'])}　·　{escape(rows[0]['revision_id'])}　·　{len(set(r['task_id'] for r in rows))} 个用例　·　{len(rows)} 次运行　·　已记录用量折算 ¥{cost:.4f}（{missing} 条无费用值）</header>
<p>严格失败的 {len(fails)} 次运行中，有 {len(correct)} 次产物正确。另有 {len(blocked)} 次未计分，已产生的费用计入总额。每条运行等权，同一用例可有多个策略。</p>
<h2>按任务查看</h2>{summarize(rows,'point')}
<h2>按批次查看</h2>{summarize(rows,'batch')}
<h2>同题比较 · {paired} 对</h2>
<p>每行比较 full 与一个候选策略，按原报告的配对名单统计。新增和丢失表示严格通过的变化。每成功成本为该策略全部配对费用除以通过数，含失败开销。</p>
<p>从“双过”列起，只看双方都通过的题。“更省”是候选费用更低的次数。百分比为候选相对 full 的变化，负数代表减少。单题中位变化先按题算费用比例，其余按合计比值。横线表示没有可用分母或数据不全。K 为题库目标规模。</p>
{comparison_table(rows)}
<h2>如何读这份表</h2><ul>
<li>严格通过沿用原始 passed。仅 pass 和 fail 进入分项统计，横线表示不适用或未计分。分项可同时失败。</li>
<li>产物正确要求文件、字段和适用的结构检查均通过。工具合规检查调用范围、工具名称、输入完整性、额外改动和适用的编辑范围。</li>
<li>正常结束检查 finished 和适用的 stages_finished。调用未知工具单列到合规，避免掩盖后续恢复。</li>
<li>Cache 要求收据正确且未提前调用工具。Repo 要求首次写入前读齐指定文件。沿用原始检查，{unwritten} 次未进入首次写入的 Repo 运行也未达标，不能据此认定发生了违规写入。其他模块无对应检查。</li>
<li>窗口预检拦截只说明当前运行配置未放行。与之配对的策略可单列完成情况，不能据此计算相对成本降幅。</li></ul>
<h2>严格失败明细</h2><p>展开实验键可看批次、停止原因与调用顺序。小屏可左右滚动。</p>{detail(fails)}
<h2>未计分明细</h2>{detail(blocked)}
</html>"""

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zips',nargs='+',type=Path)
    parser.add_argument('-o','--output',type=Path,default=Path('R3-diagnostics.html'))
    args=parser.parse_args()
    doc=render(list(read_runs(args.zips)))
    with args.output.open('x',encoding='utf-8') as f:
        f.write(doc)
    print(args.output)
