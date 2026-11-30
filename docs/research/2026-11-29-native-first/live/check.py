import sys,importlib.util,random,json
def load(p,n):
    s=importlib.util.spec_from_file_location(n,p); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
sys.dont_write_bytecode=True
L=load(sys.argv[1]+"/ledger.py","ledger"); C=load(sys.argv[2]+"/catalog.py","catalog"); fails=[]; n=0
def eq(f,want,*a):
    global n; n+=1
    try: got=f(*a)
    except Exception as e: got=type(e)
    if got!=want or (type(want) is int and type(got) is not int): fails.append((f.__name__,repr(a)[:60],str(got)[:40],str(want)[:40]))
def ref(t,w):
    if t<0: return [-x for x in ref(-t,w)]
    s=sum(w); q=[t*x//s for x in w]; r=sorted(range(len(w)),key=lambda i:(-(t*w[i]%s),i))
    for i in r[:t-sum(q)]: q[i]+=1
    return q
A=L.allocate; P=C.parse_price
for t,w in ((100,[1,1,1]),(-100,[1,1,1]),(0,[1,2]),(1,[0,0,1]),(10**30+1,[1,1,1]),(5,[1,1]),(7,[3,0,4]),(10**20,[10**18+1,10**18])): eq(A,ref(t,w),t,w)
R=random.Random(7)
for _ in range(300):
    w=[R.randint(0,50) for _ in range(R.randint(1,8))]
    if sum(w): t=R.randint(-10**6,10**6); eq(A,ref(t,w),t,w)
for t,w,e in ((1,[],ValueError),(1,[-1,2],ValueError),(1,[0,0],ValueError),(1.0,[1],TypeError),(True,[1],TypeError),(1,[True],TypeError),(1,[1.0],TypeError)): eq(A,e,t,w)
for s,v in (("S/ 1,234.50",123450),("1234.5",123450),("-3",-300),("S/-0.05",-5),("  S/  12 ",1200),("S/ -1,000",-100000),("1.15",115),("99999999999999999999.99",9999999999999999999999),("1,234,567.8",123456780),("0",0)): eq(P,v,s)
for s in ("","S/","1,23","12,34.5","1234,567",",123","1.234","nan","inf","1e3","١٢","１２","--1","1 2","-","1,,234","+1","-S/ 5","1_000","S/ S/ 1"): eq(P,ValueError,s)
for s in (None,5,b"1"): eq(P,TypeError,s)
print(json.dumps({"checks":n,"failed":len(fails),"failures":fails[:8]}))
