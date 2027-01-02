"""IDML → HTML（自前組版の版）。1字ずつ位置を決めて置く。外部と通信しない。"""
import sys,os,base64,html,io
from idml_yomu import *
import kumi
from sutairu import BOLD,fuchi
def css_font(name): return kumi.font(name)[0]
def esc(c): return html.escape(c)
def span(ch,x,y,sz,font,col,vert,extra=''):
    return f'<i style="left:{x:.2f}px;top:{y:.2f}px;font:{sz:.2f}px/{sz:.2f}px \'{font}\';{"color:"+col+";" if col!="#000000" else ""}{extra}"{"" if vert else " class=h"}>{esc(ch)}</i>'
KEN={'KentenSesameDot':'﹅','KentenWhiteSesameDot':'﹆','KentenBlackCircle':'●','KentenWhiteCircle':'○','KentenSmallBlackCircle':'•','KentenSmallWhiteCircle':'◦','KentenBlackTriangle':'▲','KentenWhiteTriangle':'△','KentenBullseye':'◎','KentenFisheye':'◉'}
def thick(a,sz,col):
    """太い書体・ふちどりの字を、太らせて見せる（画面では太い書体を持っていないため）"""
    w=2*float(a['StrokeWeight']) if fuchi(a) else sz*.05 if BOLD.match(a.get('FontStyle') or '') else 0
    return f'-webkit-text-stroke:{w:.2f}px {col};' if w else ''
def draw(line,inner_w,vert,doc,yo=0):
    """1行を描く。縦組みは右端から、横組みは上から"""
    out=[]; S=line['size']; its=line['its']; runs={}; wa=[]
    for t,p in zip(its,line['pos']):
        a=t.a; col=doc.colors.get(a.get('FillColor'),'#000000'); f=css_font(a.get('AppliedFont','')); sz=t.size; c=yo+line['y']+S/2; ex=thick(a,sz,col)
        if t.cls=='E' or t.ch in '　 \t\n': pass
        elif t.cls=='W': wa.append((t,p))
        elif vert:
            x=inner_w-c-sz/2+t.bs
            if t.tcy: out.append(f'<i class=h style="left:{x:.2f}px;top:{p+t.off:.2f}px;width:{sz:.2f}px;text-align:center;font:{sz:.2f}px/{sz:.2f}px \'{f}\'">{esc(t.ch)}</i>')
            else: out.append(span(t.ch,x,p+t.off,sz,f,col,True,ex))
        else: out.append(span(t.ch,p+t.off,c-sz/2-t.bs,sz,f,col,False,ex))
        m=KEN.get(a.get('KentenKind'))
        if m and t.cls not in 'EWT' and t.ch.strip():   # 傍点：縦組みは右、横組みは上
            q=sz/2; mid=p+t.off+(sz if t.cls in 'OXPMC' and not t.tcy else t.w)/2-q/2
            out.append(span(m,inner_w-c+sz/2+t.bs,mid,q,f"{f}','Yu Mincho",col,True) if vert else span(m,mid,c-sz/2-t.bs-q,q,f"{f}','Yu Mincho",col,False))
        if t.ruby:
            runs.setdefault(t.rid if t.cls!='E' else (t.rid,t.pi),[]).append((t,p))
    k=0
    while k<len(wa):   # 割注の1まとまりを前半・後半の2行に分けて置く
        e=k+1
        while e<len(wa) and abs(wa[e][1]-wa[e-1][1]-wa[e-1][0].w)<3: e+=1
        g=wa[k:e]; tx=''.join(t.ch for t,_ in g); h=-(-len(tx)//2); t=g[0][0]; q=t.w; ls=t.size-2*q; c=yo+line['y']+S/2; f=css_font(t.a.get('AppliedFont',''))
        for r_,ch in enumerate(tx): out.append(span(ch,inner_w-(c-t.size/2 if r_<h else c+ls/2)-q,g[0][1]+(r_%h)*q,q,f,'#000000',vert))
        k=e
    for g in runs.values():
        t=g[0][0]; a=t.a; rs=a.get('RubyFontSize',-1); rs=t.size/2 if rs<=0 else rs
        a0=g[0][1]; a1=g[-1][1]+(g[-1][0].w if g[-1][0].cls!='E' else 0); r=t.ruby.replace(' ','').replace('　','') or ' '; f=css_font(a.get('AppliedFont',''))
        dig=r.isdigit(); L=rs if dig else rs*len(r)
        base=max(q.size for q,_ in g); c=yo+line['y']+S/2
        if not vert: continue
        x=inner_w-c+base/2+t.bs+a.get('RubyYOffset',0); mid=(a0+a1)/2+a.get('RubyXOffset',0)
        if t.cls=='E': mid=a0-rs/2
        if dig: out.append(f'<i class=h style="left:{x:.2f}px;top:{mid-rs/2:.2f}px;font:{rs}px/{rs}px \'{f}\'">{r}</i>')
        else:
            step=max(rs,(a1-a0)/len(r)) if a1-a0>L else rs; st=mid-step*len(r)/2+(step-rs)/2
            for k,ch in enumerate(r): out.append(span(ch,x,st+k*step,rs,f,'#000000',True))
    return ''.join(out)
def render(doc,fit=True,img=None,lock={}):
    threads=doc.threads(); frames={}; info={}
    for sid,fr in threads.items():
        ps=doc.story(sid); vert=doc.storyx[sid].find('StoryPreference').get('StoryOrientation')=='Vertical'
        F=[]
        for n,i in fr:
            t,l,b,r=i['inset']; il=(i['h']-t-b) if vert else (i['w']-l-r); bl=(i['w']-l-r) if vert else (i['h']-t-b); C=i['cols']
            for c in range(C): F.append((((n,i['id'],c)),(il-(C-1)*i['gut'])/C if vert else (il-(C-1)*i['gut'])/C,bl))
        L,ov=kumi.compose(ps,F,vert,fit,lock.get(sid)); info[sid]=dict(paras=ps,lines=L,over=ov,frames=F,vert=vert)
        for l in L:
            if l['f'] is not None: frames.setdefault(F[l['f']][0][1],[]).append((l,F[l['f']][0][2],F[l['f']]))
    H=['<!doctype html><meta charset=utf-8><style>@page{margin:0;size:%.3fpt %.3fpt}html,body{margin:0;background:#fff;width:%.2fpx;overflow-x:hidden}.p{position:relative;overflow:hidden;contain:strict;page-break-after:always;width:%.3fpx;height:%.3fpx;zoom:1.3333333}.f{position:absolute;transform-origin:0 0;left:0;top:0}i{position:absolute;font-style:normal;white-space:pre;writing-mode:vertical-rl}i.h{writing-mode:horizontal-tb}.ov{outline:1.5px solid red}</style>'%(doc.W+.5,doc.H+.5,doc.W*4/3,doc.W,doc.H)]
    st=0
    for n,p in enumerate(doc.pages):
        H.append(f'<div class=p id=p{n+1}>')
        for it in p['items']:
            a,b,c,d,e,f=it['m']; ox,oy=ap(it['m'],it['x0'],it['y0'])
            bd=''; 
            if it['stroke'] and it['stroke'] in doc.colors and it['sw']: bd=f'box-sizing:border-box;border:{it["sw"]:.2f}px solid {doc.colors[it["stroke"]]};'
            if it['fill'] in doc.colors and it['tag']!='TextFrame': bd+=f'background:{doc.colors[it["fill"]]};'
            H.append(f'<div class=f style="width:{it["w"]:.2f}px;height:{it["h"]:.2f}px;transform:matrix({a:.5f},{b:.5f},{c:.5f},{d:.5f},{ox:.3f},{oy:.3f});{bd}">')
            if it['tag'] not in('TextFrame','EndnoteTextFrame'):
                for g in it['el']:
                    if g.tag in('PDF','Image','EPS') and img:
                        src=img(g,it)
                        if src:
                            gb=g.find('Properties/GraphicBounds'); L_,T_,R_,B_=[float(gb.get(k)) for k in('Left','Top','Right','Bottom')]; q=mat(g.get('ItemTransform'))
                            H.append(f'<div style="position:absolute;inset:0;overflow:hidden"><img src="{src}" style="position:absolute;left:0;top:0;width:{R_-L_:.2f}px;height:{B_-T_:.2f}px;transform-origin:0 0;transform:matrix({q[0]},{q[1]},{q[2]},{q[3]},{q[4]+L_*q[0]-it["x0"]},{q[5]+T_*q[3]-it["y0"]})"></div>')
            else:
                sid=it['story']; t,l,bb,r=it['inset']
                if it['master']:
                    ps=doc.story(sid)
                    for q in ps: q['chars']=[(x,y) for ch,y in q['chars'] for x in (p['name'] if ch==PG else ch)]
                    vert=doc.storyx[sid].find('StoryPreference').get('StoryOrientation')=='Vertical'
                    L,ov=kumi.compose(ps,[((n,it['id'],0),it['h'] if vert else it['w'],it['w'] if vert else it['h'])],vert,fit); LL=[(x,0,(0,it['h'] if vert else it['w'],0)) for x in L if x['f'] is not None]
                else: LL=frames.get(it['id'],[]); vert=info[sid]['vert'] if sid in info else True
                used=max((x['y']+x['size'] for x,_,_ in LL),default=0); yo=0
                if it['vj']=='CenterAlign': yo=((it['w'] if vert else it['h'])-used)/2
                C=it['cols']
                for x,c_,fr in LL:
                    off=c_*(fr[1]+it['gut']); body=draw(x,it['w']-l-r,vert,doc,yo)
                    if off or t or l: body=f'<div style="position:absolute;left:{l + (0 if vert else off)}px;top:{t+(off if vert else 0)}px">{body}</div>'
                    H.append(body)
            H.append('</div>')
        H.append('</div>')
    return ''.join(H),info
def to_pdf(html_path,pdf_path):
    import subprocess,pathlib,tempfile
    subprocess.run([r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe','--headless=new','--disable-gpu','--allow-file-access-from-files','--no-pdf-header-footer','--user-data-dir='+tempfile.gettempdir()+r'\idml_edge',f'--print-to-pdf={pdf_path}',pathlib.Path(html_path).as_uri()],check=True,capture_output=True,timeout=180)
