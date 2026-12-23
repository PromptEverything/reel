"""Review catalogue corrections without renaming files or changing item IDs."""
import difflib
import hashlib
import json
import re
import collections
import secrets
import threading
import time

from artwork import confident_match, normalized


def revision(row):
    fields=[row[k] for k in ('title','series','season','episode','mtime','size')]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:20]


class LibraryDoctor:
    def __init__(self,app,error):
        self.app,self.error=app,error
        self.cache={}
        self.matches=collections.OrderedDict()
        self.lock=threading.Lock()
        with app.db_lock,app.db:
            app.db.executescript("""
              CREATE TABLE IF NOT EXISTS doctor_edits(item TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
                title TEXT NOT NULL, season INTEGER, episode INTEGER);
              CREATE TABLE IF NOT EXISTS doctor_metadata(item TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
                tmdb_id INTEGER NOT NULL, media_type TEXT NOT NULL, year TEXT, overview TEXT);
              CREATE TRIGGER IF NOT EXISTS doctor_keep_metadata AFTER UPDATE OF year,overview ON items
              WHEN EXISTS(SELECT 1 FROM doctor_metadata m WHERE m.item=NEW.id AND
                (NEW.year IS NOT m.year OR NEW.overview IS NOT m.overview))
              BEGIN UPDATE items SET (year,overview)=(SELECT year,overview FROM doctor_metadata
                WHERE item=NEW.id) WHERE id=NEW.id; END;
              CREATE TRIGGER IF NOT EXISTS doctor_keep AFTER UPDATE OF title,season,episode ON items
              WHEN EXISTS(SELECT 1 FROM doctor_edits e WHERE e.item=NEW.id AND
                (NEW.title IS NOT e.title OR NEW.season IS NOT e.season OR NEW.episode IS NOT e.episode))
              BEGIN UPDATE items SET (title,season,episode)=(SELECT title,season,episode FROM doctor_edits
                WHERE item=NEW.id) WHERE id=NEW.id; END;
            """)

    def issues(self,after=''):
        rows=self.app.rows("""SELECT i.id,i.title,i.series,i.season,i.episode,i.mtime,i.size,i.dvd_title,
              l.kind,coalesce(a.status,CASE WHEN l.kind='tv' AND EXISTS(SELECT 1 FROM items sib
              JOIN artwork sa ON sa.item_id=sib.id WHERE sib.library_id=i.library_id AND sib.series=i.series AND sa.status='ready') THEN 'ready' END) AS art FROM items i JOIN libraries l ON l.id=i.library_id
              LEFT JOIN artwork a ON a.item_id=i.id LEFT JOIN doctor_edits e ON e.item=i.id
              WHERE i.unavailable=0 AND l.kind IN ('movies','tv') AND e.item IS NULL AND i.id>?
              ORDER BY i.id""",(after,))
        result=[]
        for row in rows:
            reasons=[]
            title=(row['title'] or '').strip()
            if row['kind']=='tv' and not row['episode']:reasons.append('Missing episode number')
            if not title or re.search(r'(?:\.\.\.|…|\b(?:title|track|episode)\s*\d+|\s[A-Za-z]{1,2})$',title,re.I):reasons.append('Check title')
            if row['art'] in ('unmatched','ambiguous','missing','no-match','review') or not row['art']:reasons.append('No metadata match')
            if reasons:
                result.append({**{k:row[k] for k in ('id','title','series','season','episode','kind')},'revision':revision(row),'reasons':reasons})
                if len(result)>40:break
        return {'items':result[:40],'after':result[39]['id'] if len(result)>40 else None}

    def remember(self,item,entry,kind):
        if type(entry.get('id')) is not int:return None
        key=secrets.token_hex(12)
        year=(entry.get('release_date') or entry.get('air_date') or '')[:4]
        with self.lock:
            self.matches[key]=(item['id'],entry['id'],kind,year,(entry.get('overview') or '')[:12000])
            while len(self.matches)>2000:self.matches.popitem(last=False)
        return key

    def candidates(self,key,season=None):
        item=self.app.item(key)
        if item['kind'] not in ('movies','tv'):raise self.error(400,'Choose a film or episode.')
        if not self.app.artwork.config()['enabled']:return {'options':[],'message':'Enable TMDB in poster settings for suggestions, or edit the entry by hand.'}
        catalog=self.app.artwork
        if item['kind']=='movies':
            hits=catalog.search(item)
            options=[{'match':self.remember(item,r,'movie'),'title':r['title'],'season':None,'episode':None,'reason':'TMDB film '+(r.get('release_date') or '')[:4]} for r in hits.get('results',[])[:5] if r.get('title')]
            return {'options':options}
        series=item['series'] or ''
        row=self.app.one("""SELECT a.tmdb_id FROM items i JOIN artwork a ON a.item_id=i.id WHERE i.library_id=? AND
              i.series=? COLLATE NOCASE AND a.media_type='tv' AND a.tmdb_id>0 ORDER BY a.locked DESC LIMIT 1""",(item['library_id'],series))
        if not row:
            hits=catalog.search(item)
            match=confident_match(series,'',hits.get('results',[]),hits.get('total_pages',1))
            if not match:return {'options':[],'message':'Match the series in poster settings, or enter the episode by hand.'}
            series_id=match['id']
        else:series_id=row['tmdb_id']
        number=int(season) if str(season).isdigit() and len(str(season))<=3 else (item['season'] if item['season'] is not None else 1)
        cache_key=(series_id,number)
        with self.lock:
            pages=self.cache.get(cache_key)
        if not pages or time.monotonic()-pages[0]>3600:
            entries=catalog._json(f'/tv/{int(series_id)}/season/{number}',{'language':'en-US'}).get('episodes',[])
            with self.lock:
                if len(self.cache)>=128:self.cache.pop(next(iter(self.cache)))
                self.cache[cache_key]=(time.monotonic(),entries)
        else:entries=pages[1]
        siblings=self.app.rows("""SELECT id,path,dvd_source,dvd_title FROM items WHERE library_id=? AND series=? COLLATE NOCASE
              AND coalesce(season,1)=? AND unavailable=0 ORDER BY path COLLATE NOCASE,dvd_title,id""",(item['library_id'],series,number))
        def file_order(row):
            parts=re.split(r'(\d+)',(row['dvd_source'] or row['path']).casefold())
            return tuple(int(part) if idx%2 else part for idx,part in enumerate(parts)),row['dvd_title'] or 0,row['id']
        siblings.sort(key=file_order)
        order=next((n for n,r in enumerate(siblings,1) if r['id']==key),None)
        title=normalized(item['title'] or '')
        options=[]
        for row in entries:
            name=row.get('name') or ''; ep=row.get('episode_number')
            if not name or type(ep) is not int:continue
            other=normalized(name); ratio=difflib.SequenceMatcher(None,title,other).ratio()
            score=ratio*45;why=[]
            if title and (ratio>=.72 or (len(title)>=6 and other.startswith(title))):score+=30;why.append('similar title')
            if item['episode']==ep:score+=60;why.append('episode number')
            if order==ep:score+=25;why.append('file order')
            if row.get('runtime') and abs(row['runtime']*60-(item['duration'] or 0))<100:score+=15;why.append('runtime')
            if why:options.append((score,{'match':self.remember(item,row,'episode'),'title':name,'season':number,'episode':ep,'reason':', '.join(why)}))
        return {'options':[r for _,r in sorted(options,key=lambda pair:-pair[0])[:5]]}

    def apply(self,changes):
        if not isinstance(changes,list) or not 1<=len(changes)<=40:raise self.error(400,'Choose up to 40 entries.')
        with self.app.db_lock,self.app.db:
            for change in changes:
                if not isinstance(change,dict):raise self.error(400,'Invalid correction.')
                row=self.app.item(change.get('id'))
                if row['kind'] not in ('tv','movies') or change.get('revision')!=revision(row):raise self.error(409,'The catalogue changed. Refresh the queue.')
                title=change.get('title')
                if not isinstance(title,str) or not 1<=len(title.strip())<=300:raise self.error(400,'Enter a title of up to 300 characters.')
                season,ep=(change.get('season'),change.get('episode')) if row['kind']=='tv' else (row['season'],row['episode'])
                if row['kind']=='tv' and not (type(season) is int and 0<=season<=999 and type(ep) is int and 1<=ep<=99999):
                    raise self.error(400,'Enter a valid season and episode number.')
                if change.get('match'):
                    with self.lock:match=self.matches.get(str(change['match']))
                    if not match or match[0]!=row['id']:raise self.error(409,'Refresh the TMDB suggestions for this entry.')
                    metadata=(*match[:3],match[3] or row['year'],match[4] or row['overview'])
                    self.app.db.execute('INSERT OR REPLACE INTO doctor_metadata VALUES(?,?,?,?,?)',metadata)
                    self.app.db.execute('UPDATE items SET year=?,overview=? WHERE id=?',(*metadata[3:],row['id']))
                params=(title.strip(),season,ep,row['id'])
                self.app.db.execute('INSERT OR REPLACE INTO doctor_edits(title,season,episode,item) VALUES(?,?,?,?)',params)
                self.app.db.execute('UPDATE items SET title=?,season=?,episode=? WHERE id=?',params)
        return {'updated':len(changes)}
