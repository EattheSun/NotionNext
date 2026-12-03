"""从工作台只读快照生成整站预览包，预览回执仅存在于内存副本。"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from local_server import ROOT, freeze_preview, publication_fields, site_settings
from site_release import generate
import editable_document


def build(output):
    source_uri = (ROOT / '官网文章.sqlite3').as_uri() + '?mode=ro'
    with closing(sqlite3.connect(source_uri, uri=True)) as source, closing(sqlite3.connect(':memory:')) as snapshot:
        source.backup(snapshot)
        snapshot.row_factory = sqlite3.Row
        editable_document.synchronize(snapshot, ROOT)
        receipt = generate(snapshot, ROOT, site_settings(snapshot), publication_fields, freeze_preview, output=output, allow_empty_preview=True)
        return output / receipt['releaseId']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    print(build(parser.parse_args().output.resolve()))
