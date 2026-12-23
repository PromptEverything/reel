"""Create small migration inputs without opening an installed catalogue."""
import contextlib
import sqlite3

from server import Reel


def legacy_catalogue(data, feature):
    app = Reel(data)
    try:
        app.write("INSERT INTO users VALUES ('viewer', 'Sample viewer', 'disabled', 0)")
        app.write("INSERT INTO sessions VALUES ('unused','viewer','unused',0)")
        app.write("INSERT INTO libraries(id,name,path,kind) VALUES (1,'Sample',?,'movies')",
                  (str(data / 'media'),))
        app.write("""INSERT INTO items(id,library_id,path,title,duration,series,season,episode,added,streams)
                     VALUES ('item',1,?,'Sample',120,'',0,0,1,'[]')""", (str(data / 'media/sample.mp4'),))
        app.write("INSERT INTO progress(user_id,item_id,position) VALUES ('viewer','item',10)")
    finally:
        app.close()
    with contextlib.closing(sqlite3.connect(data / 'reel.db')) as db, db:
        if feature == 'dvd':
            db.execute("INSERT INTO item_subsections VALUES ('item','kids')")
            db.execute('DROP TABLE dvd_scans')
            for column in ('dvd_source', 'dvd_title', 'dvd_disc'):
                db.execute('ALTER TABLE items DROP COLUMN ' + column)
        elif feature == 'subsections':
            db.execute('DROP TRIGGER preserve_series_subsection')
            for table in ('library_subsections','item_subsections','series_subsections','subsections'):
                db.execute('DROP TABLE ' + table)
        else:
            raise ValueError('Unknown migration fixture')
