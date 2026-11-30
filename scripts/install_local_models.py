"""Install selected local models with the same verified installer as the UI."""

import argparse
from pathlib import Path

from the_lab.local_artifacts import PROFILES
from the_lab.local_install import Installer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', action='append', choices=PROFILES, required=True,
                        help='Install selected weights and image projector; preserve existing models')
    parser.add_argument('--data-dir', type=Path, default=Path('data'))
    args = parser.parse_args()
    state = {}
    def progress(**values):
        changed = ('phase' in values and values['phase'] != state.get('phase')) or ('file' in values and values['file'] != state.get('file'))
        state.update(values)
        if changed:
            print(state, flush=True)
    installer = Installer(args.data_dir / 'local-inference', progress)
    for ident in args.model:
        installer.install(ident)
        print('Installed and SHA256 verified:', ident, flush=True)


if __name__ == '__main__':
    main()
