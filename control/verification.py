"""Shared command-line contract for a single ControlCode task."""

from agent.contracts import parse
from agent.verification import Verification


def add_verification(parser, *, strategies="--candidate"):
    parser.set_defaults(verification_strategies=strategies)
    group = parser.add_argument_group(f"首个任务的交付核验（需 {strategies}）")
    group.add_argument(
        "--verification",
        choices=("off", "remind", "direct"),
        help="声明核验目标后默认直接补读，remind 先提醒，off 只核验",
    )
    group.add_argument(
        "--require-read",
        action="append",
        default=[],
        metavar="FILE",
        help="按任务首句顺序指定当前来源，可重复",
    )
    group.add_argument(
        "--require-json",
        action="append",
        nargs=3,
        default=[],
        metavar=("FILE", "KEY", "JSON"),
        help="核对 JSON 顶层字段，不授予写入权限",
    )


def task_contract(parser, args):
    if not (args.verification or args.require_read or args.require_json):
        return None
    if not args.candidate:
        parser.error(f"交付核验需要 {args.verification_strategies}")
    try:
        goals = tuple((path, key, parse(value)) for path, key, value in args.require_json)
        return Verification(args.verification or "direct", tuple(args.require_read), goals)
    except (ValueError, RecursionError) as exc:
        parser.error(str(exc))
