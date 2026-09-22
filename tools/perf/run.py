#!/usr/bin/env python3
"""Platform-neutral performance test entry point for native iOS and Android."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def main(argv=None):
    from runner_cli import add_common_arguments, normalize
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser)
    args = normalize(parser, parser.parse_args(argv))
    if args.framework != 'native':
        parser.error(f'Adapter not implemented: {args.platform}/{args.framework}. Currently available: ios/native, android/native')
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
