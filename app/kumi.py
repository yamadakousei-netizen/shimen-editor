"""自前の組版：InDesign の日本語組版の決まり（約物半角・行末半角・追い込み・ぶら下げ・字送り・行送り）をまねて、1字ごとの位置を出す。"""
import functools
from fontTools.ttLib import TTFont,TTCollection
from idml_yomu import *
import glob as _g
import os as _os
WF='C:/Windows/Fonts/'
BUNDLE={}   # ブラウザ版だけ：同梱の書体 {'min':path,'go':path}
def koz(n):
    if BUNDLE: return (BUNDLE['go'],0)
    f=sorted(_g.glob(f'C:/Program Files/Adobe/*/Resources/Required/Fonts/{n}.otf'))
    if not f: f=_g.glob(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)),'ブラウザ版','部品','font','SourceHanSansJP-Regular.otf'))   # 小塚が無い PC では、同梱の源ノ角ゴシックで代える
    return (f[-1],0) if f else None
FONTS={'ＭＳ 明朝':('MS Mincho',WF+'msmincho.ttc',0),'MS Mincho':('MS Mincho',WF+'msmincho.ttc',0),'ＭＳ ゴシック':('MS Gothic',WF+'msgothic.ttc',0)}
SUB={}   # 書体の置きかえの試し（例 {'MS Mincho':('KozGo',path,0)}）
def font(name):
    if name in SUB: return SUB[name]
    if BUNDLE: return ('ShimenGo',BUNDLE['go'],0) if ('ゴ' in name or 'Go' in name) else ('ShimenMin',BUNDLE['min'],0)
    if name in FONTS: return FONTS[name]
    return ('Yu Mincho',WF+'yumin.ttf',0) if not ('ゴ' in name or 'Go' in name) else ('Yu Gothic',WF+'YuGothM.ttc',0)
@functools.lru_cache(None)
def _tt(path,i):
    f=TTCollection(path,lazy=True).fonts[i] if path.lower().endswith('ttc') else TTFont(path,lazy=True)
    return f.getBestCmap(),f['hmtx'],f['head'].unitsPerEm
@functools.lru_cache(None)
def adv(name,ch):
    _,p,i=font(name); cm,h,u=_tt(p,i); g=cm.get(ord(ch)); return h[g][0]/u if g else 1.0
OPEN=set('「『（［｛〈《【〔“‘'); CLOSE=set('」』）］｝〉》】〕”’'); PUN=set('、。，．'); MID=set('・：；')
NOSTART=CLOSE|PUN|MID|set('！？ー々ゝゞヽヾ〻〃ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ゛゜,.:;!?)]}%')   # 強い禁則の行頭
NOEND=OPEN|set('([{')
class It: __slots__=('ch','a','w','size','sc','off','cls','tr','tcy','ruby','rid','pi','lead','bs')
# 行分けの重み（手元の誌面に合わせた値）
W=dict(a=1,b=1.16,c=1.64,e=1.53,h=.77,s1=-.38,c2=0,s2=-.38)
WARI=1
def lead_of(a):
    L=a.get('Leading','Auto')
    try: return float(L)
    except ValueError: return a.get('PointSize',12)*a.get('AutoLeading',175)/100
def items(para,base,vertical):
    out=[]; cs=para['chars']; i=0; n=len(cs)
    while i<n:
        ch,a=cs[i]; it=It(); it.a=a; sz=a.get('PointSize',12); it.size=sz; it.pi=base+i; it.tr=a.get('Tracking',0)/1000*sz; it.tcy=False; it.off=0; it.lead=lead_of(a); it.bs=a.get('BaselineShift',0) or 0
        if ch!=EN and a.get('Position') in('Superscript','Subscript'):   # 上付き・下付き：58.3% に縮めて 33.3% ずらす
            up=a['Position']=='Superscript'; it.bs+=sz*((.333 if up else -.333) if vertical else (.175 if up else -.49)); sz*=.583; it.size=sz
        it.ruby=a.get('_ruby'); it.rid=a.get('_id'); it.sc=(a.get('VerticalScale',100) if vertical else a.get('HorizontalScale',100))/100
        it.ch=ch
        if a.get('Warichu')=='true':   # 割注：2字（上の行・下の行）で1つの升にして、行をまたげるようにする
            two=i+1<n and cs[i+1][1].get('Warichu')=='true'; q=sz*(a.get('WarichuSize',50) or 50)/100
            it.ch=ch+(cs[i+1][0] if two else ''); it.cls='W'; it.w=q; it.size=2*q+float(a.get('WarichuLineSpacing',0) or 0); out.append(it); i+=2 if two else 1; continue
        if ch==TBL: it.cls='T'; it.w=0; out.append(it); i+=1; continue
        if ch==EN: it.cls='E'; it.w=0; it.tr=0; out.append(it); i+=1; continue
        if ch.isascii() or ch in PG or 0xff61<=ord(ch)<=0xff9f:
            j=i
            while j<n and cs[j][0].isdigit() and cs[j][0].isascii() and cs[j][1] is a: j+=1
            if vertical and a.get('Tatechuyoko')=='true':
                while j<n and cs[j][1] is a: j+=1
                it.ch=''.join(c for c,_ in cs[i:j]); it.tcy=True
            elif vertical and 0<j-i<=int(a.get('AutoTcy',0) or 0): it.ch=''.join(c for c,_ in cs[i:j]); it.tcy=True
            if it.tcy: it.w=sz*it.sc; it.cls='C'; out.append(it); i=j; continue
            it.cls='S' if ch==' ' else 'L'; it.w=adv(a.get('AppliedFont',''),ch if ch!=PG else '0')*sz*it.sc; out.append(it); i+=1; continue
        it.cls='O' if ch in OPEN else 'X' if ch in CLOSE else 'P' if ch in PUN else 'M' if ch in MID else 'C'; it.w=sz*it.sc
        if ch=='\t': it.cls='C'; it.w=sz*2
        if it.cls in 'OXP': it.w/=2
        if it.cls=='O': it.off=-it.w
        if it.cls=='M': it.w/=2; it.off=-it.w/2
        ts=a.get('Tsume',0) or 0
        out.append(it); i+=1
    return out
def glue(x,y):
    """隣り合う2字のあいだの標準アキと、縮められる量（em は小さい方）"""
    e=min(x.size*x.sc,y.size*y.sc); a='C' if x.cls=='W' else x.cls; b='C' if y.cls=='W' else y.cls; g=0
    if 'E' in (a,b): return (0,0) if a!='E' or b not in 'O' else (e/2,e/2)
    if '　' in (x.ch,y.ch): return (0,0)
    if a in 'P' and b not in 'PX': g=.5 if b!='M' else .75
    elif a=='X' and b not in 'PX': g=.5 if b!='M' else .25
    elif b=='O' and a!='O': g=.5 if a!='M' else .25
    elif a=='M' or b=='M': g=.25 if not(a=='M' and b=='M') else .5
    elif (a=='C' and b=='L') or (a=='L' and b=='C'):
        c=x if a=='C' else y; g=.25 if c.ch!='　' else 0
    return (g*e,g*e if a!='L' and b!='L' else g*e/2)
def measure(its,i,j,hang):
    """its[i:j] を1行にしたとき：標準の長さ・縮められる量・伸ばせる箇所の数"""
    w=0;c=0;n=0; e=j-1
    while e>i and its[e].cls=='E': e-=1
    prev=None
    for k in range(i,j):
        t=its[k]
        if prev is not None:
            g,s=glue(prev,t); w+=g+(prev.tr if prev.cls!='E' else 0); c+=s
            if g==0 and prev.cls!='E' and t.cls!='E' and not(prev.cls=='L' and t.cls=='L'): n+=1
        w+=t.w
        prev=t
    if hang and its[e].cls=='P': w-=its[e].w+(its[e-1].tr if e>i else 0); 
    return w,c,n
def can(its,j):
    """j の前で行を分けてよいか"""
    if j<=0 or j>=len(its): return True
    a,b=its[j-1],its[j]
    if b.cls=='T' or a.cls=='T': return True
    if b.cls=='E': return False
    if a.cls=='W' and b.cls=='W': return True
    k=j-1
    while k>0 and its[k].cls=='E': k-=1
    a=its[k]
    if b.ch[0] in NOSTART or a.ch[-1] in NOEND: return False
    if a.cls=='L' and b.cls=='L': return False
    if a.ch==b.ch and a.ch in '…‥─―—': return False
    if a.rid is not None and a.rid==b.rid and a.ruby and a.cls!='E' and a.a.get('RubyType')=='GroupRuby': return False
    return True
_PL={}   # 1行の字の位置の控え
_BR={}   # 行分けの控え（同じ字・同じ書式・同じ行の長さなら、計算し直さない）
def breaks(its,L,indent,hang,fit=True):
    n=len(its)
    k=(round(L,4),round(indent,4),hang,fit,tuple((t.ch,t.cls,t.w,t.size,t.sc,t.tr,bool(t.ruby) and i+1<n and its[i+1].rid==t.rid and t.rid is not None and t.a.get('RubyType')=='GroupRuby') for i,t in enumerate(its)))
    r=_BR.pop(k,None)
    if r is None: r=_breaks(its,L,indent,hang,fit)
    _BR[k]=r
    if len(_BR)>3000: del _BR[next(iter(_BR))]
    return r
def _breaks(its,L,indent,hang,fit=True):
    """段落の行分け。段落全体で無理の合計が小さくなる分け方を選ぶ（fit=False なら先頭から詰める）。"""
    n=len(its); INF=1e18; best=[INF]*(n+1); nxt=[n]*(n+1); hv=[False]*(n+1); best[n]=0
    em=its[0].size if its else 1
    def opts(i,first):
        r=[]; Lx=L-(indent if first else 0)
        for j in range(i+1,n+1):
            if j<n and its[j-1].cls=='T' : pass
            w,c,m=measure(its,i,j,False)
            h=False; last=(j==n) or its[j].cls=='T' or its[j-1].cls=='T'
            if w-c>Lx+.01 :
                if hang and its[j-1].cls=='P':
                    w,c,m=measure(its,i,j,True); h=True
                    if w-c>Lx+.01: break
                else:
                    if measure(its,i,j,hang)[0]-c-em>Lx: break
                    continue
            elif hang and its[j-1].cls=='P' and w>Lx+.01:
                w,c,m=measure(its,i,j,True); h=True
            if not can(its,j): 
                continue
            u=its[0].size+its[0].tr; dd=(Lx-w)/u; pu=its[j-1].cls in 'PX'; W_=W
            if dd>=-.001: cost=0 if last else W_['a']*max(dd,0)**3
            else: cost=W_['b']+W_['c']*(-dd)+W_['c2']*(dd/max(c/u,.1))**2
            if not last or dd<0:
                if pu: cost-=W_['e']
                if h: cost-=W_['h']
            if last and i>0: cost+=W_['s1'] if j-i<=2 else W_['s2'] if j-i<=4 else 0
            r.append((j,cost,h,w))
            if its[j-1].cls=='T': break
        if not r:
            # 分けられない：入るだけ入れる
            j=i+1
            while j<n and measure(its,i,j+1,False)[0]<=Lx: j+=1
            r=[(j,1e6,False,0)]
        return r
    if fit:
        for i in range(n-1,-1,-1):
            for j,c,h,_ in opts(i,i==0):
                if c+best[j]<=best[i]+1e-9: best[i]=c+best[j]; nxt[i]=j; hv[i]=h
        res=[];i=0
        while i<n: res.append((i,nxt[i],hv[i])); i=nxt[i]
        return res
    res=[];i=0
    while i<n:
        r=opts(i,i==0); Lx=L-(indent if i==0 else 0)
        ok=[q for q in r if q[3]<=Lx+.01]; mx=ok[-1] if ok else None
        # 追い込み優先：次の字が行頭禁則のときだけ詰めて入れる
        if mx:
            j=mx[0]; lim=j
            tight=[q for q in r if q[0]>j]
            if tight and j<n and (measure(its,i,j+1,False)[0]<=Lx+.01 or its[j].ch[0] in NOSTART or not can(its,j+1) and False): mx=tight[0]
        else: mx=r[0]
        res.append((i,mx[0],mx[2])); i=mx[0]
    return res
def place(its,i,j,L,hang,just,x0):
    """1行の字の位置（行の始まりからの距離）"""
    w,c,m=measure(its,i,j,hang); d=L-w; pos=[]; x=x0; prev=None
    ex=0; sh=0
    if d<-.01 and c: sh=min(1,-d/c)
    elif just=='J' and m and d>0: ex=d/m
    elif just=='C': x+=d/2
    elif just=='R': x+=d
    for k in range(i,j):
        t=its[k]
        if prev is not None:
            g,s=glue(prev,t); x+=g-s*sh+(prev.tr if prev.cls!='E' else 0)
            if g==0 and prev.cls!='E' and t.cls!='E' and not(prev.cls=='L' and t.cls=='L'): x+=ex
        pos.append(x); x+=t.w; prev=t
    return pos
JU={'LeftAlign':'L','CenterAlign':'C','RightAlign':'R','LeftJustified':'J','CenterJustified':'J','RightJustified':'J','FullyJustified':'F','ToBindingSide':'L','AwayFromBindingSide':'R'}
def compose(paras,frames,vertical,fit=True,lock=None,grid=None):
    """frames=[(枠番号,行の長さ,行の並ぶ幅)]。戻り：行の一覧（枠・段落・字の位置）と、あふれた字数"""
    lines=[]; f=0; y=0; first=True; over=0; base=0; prevlead=None
    def nextf():
        nonlocal f,y,first; f+=1; y=0; first=True
    for pn,p in enumerate(paras):
        a=p['attr']; its=items(p,base,vertical); base+=len(p['chars'])+1
        li=a.get('LeftIndent',0); ri=a.get('RightIndent',0); fi=a.get('FirstLineIndent',0); ju=JU.get(a.get('Justification','LeftJustified'),'J')
        moji=str(a.get('Mojikumi','')); 
        if 'OneEmIndent' in moji: fi+=a.get('PointSize',10) if not its or its[0].cls!='O' else a.get('PointSize',10)/2
        hang=a.get('KinsokuHangType','None') not in('None','')
        if y>0: y+=a.get('SpaceBefore',0)
        if not its:
            b=p.get('br',a); sz=b.get('PointSize',12)
            if f<len(frames) and y+sz>frames[f][2]+.01: nextf()
            if f<len(frames): lines.append(dict(f=f,y=y,size=sz,its=[],pos=[],para=pn)); 
            y+=lead_of(b)+a.get('SpaceAfter',0); continue
        s=0; pk=None
        while s<len(its):
            if f>=len(frames): over+=len(its)-s; lines.append(dict(f=None,para=pn,its=its[s:],pos=[],y=0,size=0)); break
            Lx=frames[f][1]-li-ri; ff=f
            if its[s].cls=='T':
                T=p['tables'][its[s].a['_t']]; 
                y+=T['before'] if y>0 else 0
                r=0
                while r<len(T['rows']) and f<len(frames):
                    if y+T['rows'][r]>frames[f][2]+.5: nextf(); continue
                    cells=[c for c in T['cells'] if c['row']==r]
                    for c in cells:
                        cw=sum(T['cols'][c['col']:c['col']+c['cs']]); cx=sum(T['cols'][:c['col']]); ch=sum(T['rows'][r:r+c['rs']])
                        L2,ov=compose(c['paras'],[(0,cw,1e9)],vertical,fit); used=max((l['y']+l['size'] for l in L2),default=0)
                        dy=(ch-used)/2 if c['vj']=='CenterAlign' else 0
                        for l in L2:
                            lines.append(dict(f=f,y=y+dy+l['y'],size=l['size'],its=l['its'],pos=[q+cx for q in l['pos']],para=pn,cell=True))
                    y+=T['rows'][r]; r+=1
                y+=T['after']; s+=1; continue
            if lock is None: br=breaks(its[s:],Lx,fi if s==0 else 0,hang,fit)
            else:
                br=[]; q0=s
                for q in range(s+1,len(its)+1):
                    if q==len(its) or its[q].pi in lock or its[q].cls=='T' or its[q-1].cls=='T':
                        w_,c_,_=measure(its,q0,q,False); X=Lx-(fi if q0==0 else 0); br.append((q0-s,q-s,hang and its[q-1].cls=='P' and w_-c_>X+.05)); q0=q
            done=False; s0=s
            for (i,j,h) in br:
                i+=s0; j+=s0
                if its[i].cls=='T': done=True; s=i; break
                q=its[i:j]; sz=max(t.size for t in q)
                if grid:   # フレームグリッド：行をグリッドの行の中央にそろえる
                    gp,gs=grid
                    if first: gk=0 if sz<=gs else 1
                    if gk*gp+gs>frames[f][2]+.01: y=1e9
                    else: y=gk*gp+gs/2-sz/2
                if f<len(frames) and y+sz>frames[f][2]+.01:
                    nextf()
                    if grid: gk=0 if sz<=gs else 1; y=gk*gp+gs/2-sz/2
                    if f>=len(frames) or abs(frames[f][1]-frames[ff][1])>.01: s=i; done=True; break
                ind=fi if i==0 else 0; last=j==len(its) or its[j].cls=='T'
                jj='J' if ju=='F' else ('L' if last and ju=='J' and j==len(its) else ju)
                if pk is None: pk=[(t.cls,t.ch,t.w,t.size,t.sc,t.tr) for t in its]
                kk=(round(Lx-ind,4),h,jj,round(li+ind,4),tuple(pk[i:j])); pos=_PL.pop(kk,None)
                if pos is None: pos=place(its,i,j,Lx-ind,h,jj,li+ind)
                _PL[kk]=pos
                if len(_PL)>12000: del _PL[next(iter(_PL))]
                lines.append(dict(f=f,y=y,size=sz,its=q,pos=pos,para=pn,first=i==0))
                y+=max(t.lead for t in q); first=False
                if grid: import math; gk+=max(1,math.ceil(max(t.lead for t in q)/gp-.01))
                s=j
            if not done and s>=len(its): break
        y+=a.get('SpaceAfter',0)
    return lines,over
