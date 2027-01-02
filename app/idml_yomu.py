"""IDML を読む（表示の試作用）。書体・色・枠・段落と文字の設定を、継承をたどって1字ごとに決める。"""
import os,re,glob,functools
from lxml import etree
PG='\ue018'; EN='\ue004'; TBL='\ue0ff'; TAB='\t'
ACE={'18':PG,'4':EN,'8':'','7':'\ue007','3':'\ue003','19':''}
TABS=('PointSize','Tracking','BaselineShift','LeftIndent','FirstLineIndent','RightIndent','SpaceBefore','SpaceAfter','AutoLeading','RubyFontSize','RubyXOffset','RubyYOffset','HorizontalScale','VerticalScale','AutoTcy','Tsume','WarichuSize','WarichuLines','WarichuLineSpacing','LeadingAki','TrailingAki','Jidori','LastLineIndent')
def mul(m,n):  # 先に n、あとで m
    a,b,c,d,e,f=m; A,B,C,D,E,F=n
    return (a*A+c*B,b*A+d*B,a*C+c*D,b*C+d*D,a*E+c*F+e,b*E+d*F+f)
def mat(s): return tuple(float(v) for v in (s or '1 0 0 1 0 0').split())
def ap(m,x,y): return (m[0]*x+m[2]*y+m[4],m[1]*x+m[3]*y+m[5])
def own(e):
    d={k:v for k,v in e.attrib.items() if k not in('Self','Name','NextStyle','Imported')}
    p=e.find('Properties')
    if p is not None:
        for c in p:
            if len(c)==0 and c.text is not None: d[c.tag]=c.text.strip()
    if p is not None and p.find('AllGREPStyles') is not None:
        d['_grep']=[(r.findtext('AppliedCharacterStyle').strip(),r.findtext('GrepExpression').strip()) for r in p.find('AllGREPStyles') if r.find('GrepExpression') is not None and r.find('AppliedCharacterStyle') is not None]
    for k in TABS:
        if k in d:
            try: d[k]=float(d[k])
            except ValueError: pass
    return d
@functools.lru_cache(maxsize=120)
def _parse(b): return etree.fromstring(b,etree.XMLParser(huge_tree=True))
class Doc:
    def __init__(s,dir):
        R=lambda p: _parse(dir[p])   # dir は 部品名→中身 の辞書
        s.sty={}; s._sc={}
        for e in R('Resources/Styles.xml').iter('ParagraphStyle','CharacterStyle'): s.sty[e.get('Self')]=own(e)
        s.colors={}
        for e in R('Resources/Graphic.xml').iter('Color'): s.colors[e.get('Self')]=s.rgb(e)
        dm=R('designmap.xml')
        s.spreads=[R(e.get('src'))[0] for e in dm if e.tag.endswith('}Spread')]
        s.masters={(m:=R(e.get('src'))[0]).get('Self'):m for e in dm if e.tag.endswith('}MasterSpread')}
        s.storyx={(m:=R(e.get('src')).find('Story')).get('Self'):m for e in dm if e.tag.endswith('}Story')}
        s.hidden={l.get('Self') for l in dm.iter('Layer') if l.get('Visible')=='false' or l.get('Printable')=='false'}
        pf=R('Resources/Preferences.xml'); dp=next(pf.iter('DocumentPreference')); s.W=float(dp.get('PageWidth')); s.H=float(dp.get('PageHeight'))
        s._rng=None; s.pages=s._pages()
        first={sid:fr[0][0] for sid,fr in s.threads().items()}   # 後注の番号：頁の順に通しで
        s.endn={}
        for sid in sorted(s.storyx,key=lambda k:first.get(k,1e9)):
            for e in s.storyx[sid].iter('Endnote'): s.endn[e.get('Self')]=len(s.endn)+1
    def rgb(s,e):
        v=[float(x) for x in e.get('ColorValue').split()]
        if e.get('Space')=='CMYK':
            c,m,y,k=[x/100 for x in v]; return '#%02x%02x%02x'%tuple(round(255*(1-x)*(1-k)) for x in(c,m,y))
        if e.get('Space')=='RGB': return '#%02x%02x%02x'%tuple(round(x) for x in v)
        return '#000000'
    def style(s,name):
        if name not in s._sc: s._sc[name]=s._style(name)
        return s._sc[name]
    def _style(s,name):
        e=s.sty.get(name)
        if e is None: return {}
        b=e.get('BasedOn'); base={}
        if b:
            if b not in s.sty: b=name.split('/')[0]+'/'+b
            if b!=name: base=s.style(b)
        d=dict(base); d.update({k:v for k,v in e.items() if k!='BasedOn'}); return d
    # ---- 文章
    def story(s,sid):
        paras=[]; cur=None; ctx=s
        def newp(pa):
            nonlocal cur; cur=dict(attr=pa,chars=[],tables=[]); paras.append(cur)
        def content(e,ca):
            txt=[(e.text or '')]
            for c in e:
                if isinstance(c,etree._ProcessingInstruction): txt.append(s._rng if s._rng and (c.text or '').strip()=='4' else ACE.get((c.text or '').strip(),''))
                txt.append(c.tail or '')
            for ch in ''.join(txt).replace('\ufeff',''): cur['chars'].append((ch,ca))
        def walk(e,pname,pl,cl,cname,ruby=None):
            nonlocal cur
            for c in e:
                if not isinstance(c.tag,str): continue
                t=c.tag
                if t=='ParagraphStyleRange':
                    p=c.get('AppliedParagraphStyle'); o=own(c); base=dict(s.style('ParagraphStyle/$ID/[No paragraph style]')); base.update(s.style(p)); base.update(o); base['_p']=p
                    if cur is None: newp(base)
                    else:
                        if not cur['chars'] and not cur['tables']: cur['attr']=base
                    walk(c,p,base,{},None)
                elif t=='CharacterStyleRange':
                    a=dict(pl); a.update(s.style(c.get('AppliedCharacterStyle'))); a.update(own(c)); a['_id']=id(c); a['_cs']=c.get('AppliedCharacterStyle')
                    if c.get('RubyFlag')=='1': a['_ruby']=c.get('RubyString')
                    walk(c,pname,pl,a,None)
                elif t=='Content': content(c,cl)
                elif t=='Br':
                    cur['br']=cl; newp(pl)
                elif t=='Endnote':
                    a=dict(cl); a['_ruby']=str(s.endn.get(c.get('Self'),'?')); cur['chars'].append((EN,a))
                elif t=='Table':
                    cur['chars'].append((TBL,dict(cl,_t=len(cur['tables'])))); cur['tables'].append(s.table(c))
                elif t=='EndnoteRange': s._rng=str(s.endn.get(c.get('SourceEndnote'),'')); walk(c,pname,pl,cl,None); s._rng=None
                elif t in('HyperlinkTextSource','XMLElement','CrossReferenceSource','Change','HyperlinkTextDestination'): walk(c,pname,pl,cl,None)
                elif t=='Footnote': s.foot=getattr(s,'foot',0)+1; cur['chars'].append((EN,dict(cl,_ruby=str(s.foot))))
        walk(s.storyx[sid],None,{},{},None)
        if paras and not paras[-1]['chars']: paras.pop()
        for q in paras:   # 正規表現スタイル
            t=None
            for cs,ex in q['attr'].get('_grep',[]):
                t=t or ''.join(c for c,_ in q['chars']); st=s.style(cs)
                try: it=list(re.finditer(ex,t))
                except re.error: continue
                for g in it:
                    for k in range(*g.span()):
                        c,a=q['chars'][k]; a=dict(a); a.update({x:y for x,y in st.items() if x not in('SplitDocument','EmitCss','IncludeClass')}); q['chars'][k]=(c,a)
        return paras
    def table(s,t):
        T=dict(rows=[float(r.get('SingleRowHeight')) for r in t.findall('Row')],cols=[float(r.get('SingleColumnWidth')) for r in t.findall('Column')],before=float(t.get('SpaceBefore',0)),after=float(t.get('SpaceAfter',0)),cells=[])
        for c in t.findall('Cell'):
            x,y=map(int,c.get('Name').split(':')); sid='cell'+c.get('Self')
            s.storyx[sid]=c
            T['cells'].append(dict(col=x,row=y,cs=int(c.get('ColumnSpan')),rs=int(c.get('RowSpan')),vj=c.get('VerticalJustification','TopAlign'),paras=s.story(sid)))
        return T
    # ---- 頁と枠
    def _items(s,e,m,out):
        for c in e:
            if c.tag in('TextFrame','Rectangle','Polygon','Oval','GraphicLine','Group','EndnoteTextFrame'):
                if c.get('Visible')=='false' or c.get('ItemLayer') in s.hidden: continue
                M=mul(m,mat(c.get('ItemTransform')))
                if c.tag=='Group': s._items(c,M,out); continue
                pts=[tuple(map(float,p.get('Anchor').split())) for g in c.findall('Properties/PathGeometry') for p in g.iter('PathPointType')]
                if not pts: continue
                xs,ys=zip(*pts); it=dict(id=c.get('Self'),tag=c.tag,m=M,x0=min(xs),y0=min(ys),w=max(xs)-min(xs),h=max(ys)-min(ys),story=c.get('ParentStory'),prev=c.get('PreviousTextFrame'),next=c.get('NextTextFrame'),stroke=c.get('StrokeColor'),sw=float(c.get('StrokeWeight') or 0),fill=c.get('FillColor'),el=c)
                tp=c.find('TextFramePreference'); it['cols']=1; it['gut']=0; it['vj']='TopAlign'; it['inset']=[0]*4
                if tp is not None:
                    it['cols']=int(tp.get('TextColumnCount','1')); it['gut']=float(tp.get('TextColumnGutter') or 14.17); it['vj']=tp.get('VerticalJustification','TopAlign'); it['fbo']=tp.get('FirstBaselineOffset')
                    v=[float(q.text) for q in tp.iter('ListItem')]
                    if len(v)==4: it['inset']=v
                it['center']=ap(M,(min(xs)+max(xs))/2,(min(ys)+max(ys))/2)
                out.append(it)
    def _pages(s):
        out=[]
        def page_rects(sp):
            r=[]
            for p in sp.findall('Page'):
                y0,x0,y1,x1=map(float,p.get('GeometricBounds').split()); m=mat(p.get('ItemTransform')); a=ap(m,x0,y0); b=ap(m,x1,y1); r.append((p,a[0],a[1],b[0],b[1]))
            return r
        def on(it,r): return r[1]-1<=it['center'][0]<=r[3]+1 and r[2]-1<=it['center'][1]<=r[4]+1
        def master(mid,tx,seen=()):
            ms=s.masters.get(mid)
            if ms is None or mid in seen: return []
            rs=page_rects(ms); r=min(rs,key=lambda q:abs(q[1]-tx)); its=[]; s._items(ms,(1,0,0,1,0,0),its)
            up=master(r[0].get('AppliedMaster'),r[1],seen+(mid,))
            res=[]
            for it in its:
                if on(it,r): it=dict(it,m=mul((1,0,0,1,-r[1],-r[2]),it['m']),master=True); res.append(it)
            return up+res
        for sp in s.spreads:
            its=[]; s._items(sp,(1,0,0,1,0,0),its)
            for r in page_rects(sp):
                pg=dict(name=r[0].get('Name'),w=r[3]-r[1],h=r[4]-r[2],items=[])
                if sp.get('ShowMasterItems')!='false': pg['items']+=[i for i in master(r[0].get('AppliedMaster'),r[1])]
                pg['items']+=[dict(i,m=mul((1,0,0,1,-r[1],-r[2]),i['m']),master=False) for i in its if on(i,r)]
                out.append(pg)
        return out
    def threads(s):
        """本文の枠を連結の順に並べる：story -> [(頁番号,枠)]"""
        fr={i['id']:(n,i) for n,p in enumerate(s.pages) for i in p['items'] if i['story'] and not i['master']}
        T={}
        allf={e.get('Self'):e for sp in s.spreads for e in sp.iter('TextFrame','EndnoteTextFrame')}
        for fid,e in allf.items():
            if e.get('PreviousTextFrame','n')=='n':
                L=[]; k=fid
                while k and k!='n' and k in allf:
                    if k in fr: L.append(fr[k])
                    k=allf[k].get('NextTextFrame')
                if L: T[e.get('ParentStory')]=L
        return T
