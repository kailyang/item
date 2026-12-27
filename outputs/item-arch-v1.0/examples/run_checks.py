"""离线验收样例。Python 3.9+，仅标准库。数据虚构，无网络与文件写入。"""
import copy
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path
from collections import Counter
import unittest

CFG = json.loads(Path(__file__).with_name("plans.json").read_text(encoding="utf-8-sig"))
GRADES = ["O","E","S","IN","UN"]
FIELDS = {"DELIVERY", "QUALITY", "COOP"}
GAPS = {"数据未入湖","指标未采到","记录被隔离","目标值缺失","未绑定已生效引擎"}

def require(value, msg):
    if not value:
        raise ValueError(msg)

def gate(total, isolated, hard=False):
    require(0 <= isolated <= total, "计数错误")
    if hard:
        return "FAILED"
    if total == 0:
        return "CHECK_EMPTY"
    return "WARN" if isolated * 100 > total * 5 else "PASS"

def load(obj):
    """在启动时复制已验证版本，返回可复算的演示清单。"""
    c = copy.deepcopy(obj)
    q, a = c["quant"], c["ai"]
    require(q["op"] == "UPD" and a["op"] == "WEIGHTED_RATIO", "未注册算子")
    require(q["gradeOrder"] == GRADES and len(q["gradeShareBp"]) == 5, "五档")
    names = [k for k, _ in a["fields"]]
    require(len(names) == len(set(names)) and set(names) <= FIELDS, "未知、重复或禁用字段")
    for weights in (q["gradeShareBp"], [w for k,w in a["fields"]]):
        require(all(type(w) is int and w >= 0 for w in weights) and sum(weights)==10000, "权重")
    require(a["missing"] == "NO_RESULT" and a["range"] == [0,100] and a["unit"]=="ratio", "输入契约")
    require([x[0] for x in a["bands"]] == GRADES[::-1], "档位不全或乱序")
    left = 0
    for _, lo, hi in a["bands"]:
        require(left == lo < hi, "区间交叠或断档")
        left = hi
    require(left == 100, "上界")
    canonical = json.dumps(c, sort_keys=True, separators=(",",":")).encode()
    return c, hashlib.sha256(canonical).hexdigest()

def grade(a, score):
    for name, lo, hi in a["bands"]:
        if lo <= score < hi or score == hi == 100:
            return name
    raise ValueError("超出量程")

def ai_score(a, row):
    parts = {}
    for key, bp in a["fields"]:
        if row.get(key) is None:
            return None
        x = D(row[key])
        require(x.is_finite() and 0 <= x <= 1, "比例")
        parts[key] = x * bp / 100
    total = sum(parts.values())
    return total, grade(a, total), parts

def upd(q, points):
    c = q["coefficients"]
    return D(points) * D(c["job"]) * D(c["team"]) + D(q["adjustment"])

def group_grades(q, group_scores):
    """示范全组归并切档。同分按组内最佳名次暂定并标记跨档复核。"""
    from itertools import groupby
    from decimal import ROUND_FLOOR
    n = len(group_scores)
    cuts, acc = [], 0
    for share in q["gradeShareBp"]:
        acc += share
        cuts.append(int((D(acc)*n/10000).to_integral_value(rounding=ROUND_FLOOR)))
    results, start = {}, 0
    for _, group in groupby(sorted(group_scores.items(), key=lambda p:-p[1]), key=lambda p:p[1]):
        people = list(group)
        end = start + len(people)
        band = next(i for i,cut in enumerate(cuts) if cut > start)
        for eid, _ in people:
            results[eid] = (GRADES[band], end > cuts[band])
        start = end
    return results

def project(eid, quant, ai=None, reason=None, passed=True):
    out = {"eid":eid,"cycle":"2027H1","runId":"R27","packageVersion":1}
    if quant is None:
        require(reason in GAPS, "空缺缺少原因")
        return dict(out, gapReason=reason)
    require(reason is None, "主分与空缺冲突")
    out["primary"] = {"score":quant[0],"grade":quant[1]}
    if ai:
        out["aiAttachment"] = {"score":ai[0],"grade":ai[1],"conflict":ai[1]!=quant[1]}
    out["interpretation"] = ({"status":"PASSED","text":"已核验的示例文本"} if passed else
                             {"status":"MISSING","reason":"审查未通过"})
    return out

def check(roster, packets):
    require(Counter(p["eid"] for p in packets)==Counter(roster), "缺失、多余或重复人员")
    require(len(set(roster))==len(roster), "名单重复")
    stats = Counter()
    for p in packets:
        require((p["runId"],p["cycle"],p["packageVersion"])==("R27","2027H1",1), "版本")
        if "gapReason" in p:
            require(p["gapReason"] in GAPS and set(p)=={"cycle","runId","packageVersion","eid","gapReason"}, "空缺包越界")
            stats["G"]+=1
            continue
        require(p.get("primary",{}).get("grade") in GRADES and p["primary"].get("score") is not None, "主分")
        stats["Q"]+=1
        if "aiAttachment" in p:
            a=p["aiAttachment"]
            require(a["grade"] in GRADES and a["conflict"]==(p["primary"]["grade"]!=a["grade"]), "冲突标记")
            stats["A"]+=1
        t=p.get("interpretation",{})
        if t.get("status")=="PASSED":
            require(t.get("text"), "缺正文")
            stats["L"]+=1
        else:
            require(t.get("status")=="MISSING" and t.get("reason") and "text" not in t, "审查正文外泄")
            stats["M"]+=1
    return dict(stats)

class Acceptance(unittest.TestCase):
    def test_gate(self):
        self.assertEqual([gate(5200,312),gate(8000,312),gate(100,5),gate(0,0),gate(5200,312,True)],
                         ["WARN","PASS","PASS","CHECK_EMPTY","FAILED"])
    def test_ratio(self):
        self.assertEqual(D(75+15)/(80+20), D("0.90"))
        self.assertNotEqual((D(75)/80+D(15)/20)/2, D("0.90"))
    def test_invalid_config(self):
        for branch, key, value in [("quant","gradeShareBp",[1000,2000,3000,2000,1000]),
            ("ai","fields",[["quant_grade",10000]]), ("ai","fields",[["DELIVERY",9000]])]:
            cfg=copy.deepcopy(CFG)
            cfg[branch][key]=value
            self.assertRaises(ValueError, load, cfg)
        cfg=copy.deepcopy(CFG)
        cfg["ai"]["bands"][3][1]=81
        self.assertRaises(ValueError, load, cfg)
    def test_frozen(self):
        current=copy.deepcopy(CFG)
        old,old_hash=load(current)
        current["quant"].update(id="UPD-v4",adjustment="5")
        current["inputSet"]="I19"
        new,new_hash=load(current)
        self.assertNotEqual(new_hash,old_hash)
        self.assertEqual((old["inputSet"],upd(old["quant"],"80")), ("I18",D("94.4")))
        self.assertEqual(upd(new["quant"],"80"),D("97.4"))
    def test_shard_merge(self):
        q=load(CFG)[0]["quant"]
        joined={**{i:D(100-i) for i in range(0,10,2)},**{i:D(100-i) for i in range(1,10,2)}}
        self.assertEqual(Counter(g for g,_ in group_grades(q,joined).values()),dict(O=1,E=2,S=4,IN=2,UN=1))
        joined[1]=joined[0]
        self.assertEqual(group_grades(q,joined)[1],("O",True))
    def test_independent(self):
        c,_=load(CFG)
        a=c["ai"]
        row=dict(c["testRow"],quant_score=1)
        self.assertEqual(ai_score(a,row),(83,"E",{"DELIVERY":45,"QUALITY":24,"COOP":14}))
        self.assertEqual(ai_score(a,row),ai_score(a,dict(row,quant_score=99)))
        self.assertIsNone(ai_score(a,dict(row,COOP=None)))
        self.assertEqual([grade(a,i) for i in [0,50,65,80,90,100]],["UN","IN","S","E","O","O"])
    def test_projection(self):
        self.assertTrue(project("E10001",(76.4,"S"),(83,"E"))["aiAttachment"]["conflict"])
        gap=project("E10002",None,(83,"E"),"目标值缺失")
        self.assertNotIn("aiAttachment",gap)
        self.assertRaises(ValueError,check,["E10002"],[dict(gap,aiAttachment={})])
        p=project("E10003",(76.4,"S"),passed=False)
        p["interpretation"]["text"]="拦截内容"
        self.assertRaises(ValueError,check,["E10003"],[p])
    def test_as_of(self):
        c,_=load(CFG)
        revisions=[("2027-06-30","B18",90,100),("2027-07-03","B19",90,101)]
        def cutoff_score(cutoff):
            _,ref,hit,total=max(x for x in revisions if x[0]<=cutoff)
            row=dict(c["testRow"],DELIVERY=D(hit)/total)
            score,band,_=ai_score(c["ai"],row)
            return ref,score.quantize(D("0.01")),band
        self.assertEqual(cutoff_score("2027-07-03"),("B19",D("82.55"),"E"))
        self.assertEqual(cutoff_score("2027-06-30"),("B18",D("83.00"),"E"))
    def test_delivery(self):
        roster=list(range(3280))
        packets=[project(i,(76.4,"S"),(83,"E") if i<3200 else None,passed=i<3264)
                 if i<3268 else project(i,None,(83,"E"),"目标值缺失") for i in roster]
        self.assertEqual(check(roster, packets),dict(Q=3268,G=12,A=3200,L=3264,M=4))
        self.assertRaises(ValueError,check,roster,[packets[0],*packets[:-1]])
        keys=[(p["cycle"],p["runId"],p["eid"],p["packageVersion"]) for p in packets]
        self.assertEqual(len(set(keys+[keys[0]])),3280)

if __name__=="__main__":
    unittest.main(verbosity=2)
