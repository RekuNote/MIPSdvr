"""Read-only inspection of the original NPK database's channel metadata."""
import sqlite3
from pathlib import Path
path=Path('/mnt/d/OpenTE3-Translation/linuxfs/runtime/db/NpkDb.sqlite')
with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
    db.execute('PRAGMA query_only=ON')
    for query in ('SELECT channelSourceId,channelBits,COUNT(*) FROM CsChannel GROUP BY channelSourceId,channelBits',
        'SELECT channelId,majorNumber,minorNumber,channelBits,callsign FROM MergedChannel LIMIT 20',
        'SELECT channelSourceId,channelId,majorNumber,minorNumber,channelBits,callsign FROM CsChannel WHERE majorNumber IN (61,66,93,96)'):
        print(query)
        for row in db.execute(query):print(row)
