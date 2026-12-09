#!/usr/bin/env python3
"""从 auto.log 提取每轮布局篡改测试结果"""
import re,sys
NAMES={0:'空',1:'司令',2:'军长',3:'师长',4:'旅长',5:'团长',6:'营长',7:'连长',8:'排长',9:'工兵',10:'炸弹',11:'地雷',12:'军旗'}
log=open(sys.argv[1] if len(sys.argv)>1 else 'captures/auto.log','rb').read().decode('utf-8','ignore')
lines=log.splitlines()
cur=None; events=[]
for ln in lines:
    m=re.match(r'=== ROUND (\d+) mode=(\S+)',ln)
    if m: cur={'round':int(m.group(1)),'mode':m.group(2),'sent':None,'rec99':None,'layout_field':None,'verdict':None}; events.append(cur); continue
    if cur is None: continue
    if '已篡改' in ln:
        cur['sent']=ln.split('->')[-1].strip()[:95]
    m=re.search(r'S>C cmd=0x[0-9a-f]{4} len=99 plain=([0-9a-f ]+)',ln)
    if m:
        b=bytes.fromhex(m.group(1))
        cur['rec99']=b.hex(' ')
        field=b[0x27:0x27+30]
        cur['layout_field']=field.hex(' ')
        cur['verdict']='布局字段全0(拒收)' if field==b'\0'*30 else '布局字段有数据(接受?)'
for e in events:
    print(f"R{e['round']} {e['mode']:20s} sent={'Y' if e['sent'] else 'N'}  {e['verdict'] or '无99字节记录'}")
    if e['layout_field'] and e['layout_field']!='00 '*30:
        print("     字段:",e['layout_field'])
