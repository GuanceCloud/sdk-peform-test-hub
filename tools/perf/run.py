#!/usr/bin/env python3
"""Shared performance entry point for native and Cocos hosts."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def main(argv=None):
    from runner_cli import add_common_arguments, normalize
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser)
    selector = argparse.ArgumentParser(add_help=False)
    selector.add_argument('--framework', default='native')
    selector.add_argument('--platform')
    selected, _ = selector.parse_known_args(argv)
    if selected.framework == 'cocos':
        from runner_cli import add_cocos_arguments
        add_cocos_arguments(parser)
    elif selected.framework == 'native' and selected.platform == 'android':
        from runner_cli import add_android_arguments
        add_android_arguments(parser)
    elif selected.framework == 'native' and selected.platform == 'ios':
        from runner_cli import add_ios_arguments
        add_ios_arguments(parser)
    args = normalize(parser, parser.parse_args(argv))
    if args.framework == 'cocos':
        from profile_contract import validate_capability
        try:
            validate_capability(args)
        except ValueError as error:
            parser.error(str(error))
        directory = ROOT / 'cocos/tools'
        sys.path.insert(0, str(directory))
        spec = importlib.util.spec_from_file_location('cocos_run_adapter', directory / 'run.py')
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        return adapter.main(argv, shared=True)
    if args.framework != 'native':
        parser.error(f'Adapter not implemented: {args.platform}/{args.framework}')
    if args.platform == 'android':
        from android_runner import main as android_main
        return android_main(argv)
    # Load by file to avoid importing this entry point again as the iOS run module.
    directory = ROOT / 'ios/tools'
    sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location('ios_run_adapter', directory / 'run.py')
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter.main(argv)


if __name__ == '__main__':
    sys.exit(main())
