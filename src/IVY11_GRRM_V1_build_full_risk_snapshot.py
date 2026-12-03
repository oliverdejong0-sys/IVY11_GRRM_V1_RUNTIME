#!/usr/bin/env python3
"""V7 dynamic, diagnostic only. Reconstructed BASE V3 transitions, not original
production parity. Current-vintage replay with original publication lags; no PIT
backtest claims. No frozen current values or IVY allocation authority."""
from __future__ import annotations
import datetime as dt
import hashlib, importlib.util, json, math, os, sys, tempfile, zipfile
from pathlib import Path
import numpy as np
import pandas as pd
import requests
import IVY11_GRRM_V1_build_fast_snapshot as fast_module

ROOT=Path(__file__).resolve().parents[1]
ANCHOR=pd.Timestamp("2026-10-02")
REVISION="V7.0_DYNAMIC_DIAGNOSTIC"
SCHEMA="IVY11_GRRM_V1_FULL_RISK_V2"
REGIMES={1:"Kapitulation / Bodenbildung",2:"Frühe Erholung",3:"Gesunder Bullenmarkt",
4:"Reifer Bullenmarkt",5:"Überhitzung / Fragilität",6:"Stress / beginnender Bärenmarkt",7:"Systemischer Crash"}
WEIGHTS={"BASE_VP":.45,"MSP_MARKET":.25,"MSP_CREDIT_CONTROL":.20,"MSP_VOL":.10}
IMAGE="https://raw.githubusercontent.com/oliverdejong0-sys/IVY11_GRRM_V1_RUNTIME/7d4c4d630f264e24f4288e2f913aefdb78ec5ca0/docs/IVY11_GRRM_V1-Boom_Bust_7_Regime_V6_FINAL.png"
METHOD="RECONSTRUCTED_BASE_V3_CURRENT_VINTAGE_REPLAY"
SLOW={"NFCI":("NFCI",21),"T10Y3M":("DAILY",7),"SAHM":("MONTHLY35",100),
      "CAPE":("MONTHLY35",110),"CREDIT_GAP":("QUARTERLY120",250),"DSR":("QUARTERLY120",250)}
HASHES={'base_diagnostic/original_pruefdateien/GU_original.py': '8c161c6b40390a7f3b1520b5b1d5359ccf4cebc1080b8983ec802020db7d069d', 'base_diagnostic/original_pruefdateien/HI_original.py': '7f6620b713cb9b480522c1df8144bd7d90656fb7bafb61e08dc350c16b6ff732', 'base_diagnostic/original_pruefdateien/HE_rekonstruktion.py': '2e48ddbee63bb840660412fd8a50b7834495a0b26db8d939f4417918c53d7440', 'base_diagnostic/original_pruefdateien/HF_rekonstruktion.json': 'd5563e65a8721fc8e91846f21eda5c649752bafd73752dcb8a4683fd4c4e33f9', 'base_diagnostic/original_pruefdateien/HG_original.csv': '134181241cde1ccd3cff048b95b51c7e1bb1ca6b5c5b042ca44b986c41b44a43', 'base_diagnostic/original_pruefdateien/HH_BIS_Official_Schema_Adapter.py': 'de2f5551be5092ff893f7bbebad35bc9443d1ae8a40f906115e1fedac7446645', 'base_diagnostic/IVY11_BASE_Online_Abnahme.py': '68bfb0817ddaffbfc9e4c9ef381870dd244de553afe3c8c007e88dca0fe756a4'}

def require(ok,msg):
    if not ok: raise ValueError(msg)

def load_sources(bundle,tmp):
    with zipfile.ZipFile(bundle) as z:
        for name,expected in HASHES.items():
            raw=z.read(name)
            require(hashlib.sha256(raw).hexdigest()==expected,"Research bundle hash mismatch: "+name)
            (tmp/Path(name).name).write_bytes(raw)
    def mod(name):
        spec=importlib.util.spec_from_file_location(name,tmp/(name+".py"))
        m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
    return (mod("GU_original"),mod("HI_original"),mod("HE_rekonstruktion"),
            mod("HH_BIS_Official_Schema_Adapter"),mod("IVY11_BASE_Online_Abnahme"))

def utcnow(): return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
def pressure(vp,market,credit,vol):
    xs=[float(v) for v in (vp,market,credit,vol)]
    require(all(math.isfinite(x) and 0<=x<=100 for x in xs),"Risk Pressure inputs invalid")
    return sum(x*w for x,w in zip(xs,WEIGHTS.values()))
def classify(x):
    return next(s for lim,s in [(25,"NIEDRIG"),(45,"NORMAL"),(60,"ERHÖHT"),(75,"HOCH"),(90,"SEHR HOCH"),(100.000000001,"AKUTER SYSTEMISCHER STRESS")] if x<=lim)

def expected_sessions(now=None):
    import pandas_market_calendars as mcal
    now=pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    require(now.tzinfo is not None,"Timezone required")
    cal=mcal.get_calendar("NYSE")
    sched=cal.schedule(start_date=ANCHOR.date(),end_date=now.date())
    # 90 minutes allowed for daily close publication; no incomplete session.
    return pd.DatetimeIndex(sched.index[sched.market_close+pd.Timedelta(minutes=90)<=now]).tz_localize(None)

def check_fast(fast,ctx,sessions):
    target=pd.Timestamp(fast["target_market_date"])
    require(len(sessions)>0 and target==sessions[-1],"FAST is not latest completed NYSE session")
    expected=set(sessions[sessions>ANCHOR])
    require(set(pd.Timestamp(x["Date"]) for x in ctx["rows"])==expected,"Incomplete FAST market-session replay")
    for key in ["spy","vix"]:
        dates=set(pd.to_datetime(ctx[key].Date))
        require(expected<=dates,key+" session data missing")
    return target

def acquire_macro(hi,bis,online):
    key=os.environ.get("FRED_API_KEY","")
    require(bool(key),"FRED_API_KEY missing")
    logs=[]; raw={}
    with requests.Session() as session:
        for sid,name in [("NFCI","NFCI"),("T10Y3M","T10Y3M"),("SAHMREALTIME","SAHM")]:
            raw[name]=online.request_official_fred(session,sid,key,logs).rename(columns={sid:"value"})
        raw["CAPE"],provider,blob=online.fetch_shiller_official(session)
        logs.append({"series":"CAPE","provider":provider,"raw_sha256":hashlib.sha256(blob).hexdigest()})
        for flow,k,n in [("WS_CREDIT_GAP","Q.US.P.A.C","CREDIT_GAP"),("WS_DSR","Q.US.P","DSR")]:
            raw[n],provider,blob=online.fetch_bis_official(session,bis,flow,k)
            logs.append({"series":n,"provider":provider,"raw_sha256":hashlib.sha256(blob).hexdigest()})
    return {k:hi.stamp_available(raw[k],policy) for k,(policy,_) in SLOW.items()},logs

def macro_dates(slow,target):
    out={}
    for k,(_,max_age) in SLOW.items():
        x=slow[k].loc[slow[k].available_date<=target].sort_values("available_date")
        require(not x.empty,k+" unavailable")
        require(x.obs_date.is_unique and np.isfinite(x.value).all(),k+" invalid history")
        row=x.iloc[-1]; age=(target-row.obs_date).days
        require(0<=age<=max_age,k+" stale: "+str(row.obs_date.date()))
        out[k]={"observation_date":str(row.obs_date.date()),"eligible_date":str(row.available_date.date()),"age_days":age}
    return out

def replay(target,ctx,slow,hg,gu,hi,kernel):
    require(target>ANCHOR,"No dynamic replay after frozen anchor")
    hist={pd.Timestamp(k):float(v) for k,v in hg["MSP"].dropna().items()}
    marketdays={pd.Timestamp(x["Date"]):x for x in ctx["rows"]}
    vix=ctx["vix"].rename(columns={"VIX":"VIXCLS"})
    vix=vix[vix.Date>=pd.Timestamp("1990-01-01")]
    results=[]
    for day in pd.bdate_range(ANCHOR+pd.offsets.BDay(1),target):
        # The BASE calendar includes weekdays on market holidays (original V3 semantics).
        dates=macro_dates(slow,day)
        s=hi.component_scores_from_sources(slow,day)
        mkt,_,_=gu.market_score_from_equity(ctx["equity"].loc[:day],day)
        vol,vd,_=gu.native_current_score(vix,"VIXCLS",day,True)
        b,bd,_=gu.native_current_score(ctx["baa"],"BAA10Y",day,True)
        a,ad,_=gu.native_current_score(ctx["aaa"],"AAA10Y",day,True)
        require((day-vd).days<=(0 if day in marketdays else 4),"BASE VIX observation missing")
        require(max((day-bd).days,(day-ad).days)<=4,"BASE credit data stale")
        credit=(b+a)/2
        vals=[mkt,credit,s["N_NFCI"],vol,s["VP_VALUATION"],s["VP_CURVE"],s["VP_CREDITCYCLE"],s["MACRO_CONFIRM"]]
        require(all(math.isfinite(x) and 0<=x<=100 for x in vals),"Invalid BASE components")
        msp=sum(vals[:4])/4
        lag=day-pd.offsets.BDay(20)
        require(lag in hist,"Exact 20-business-day MSP history missing")
        delta=msp-hist[lag]
        result=kernel.update(*vals,delta)
        require(abs(result["MSP"]-msp)<1e-10,"BASE MSP mismatch")
        hist[day]=msp
        results.append({"Date":day,**result,"MSP_D20":delta,"VP_VALUATION":vals[4],"VP_CURVE":vals[5],
                        "VP_CREDITCYCLE":vals[6],"N_NFCI":vals[2],"BASE_MSP_VOL":vol,
                        "BASE_MSP_CREDIT":credit,"BASE_MSP_MARKET":mkt,"source_dates":dates})
    return results

def build_snapshot(fast,rows,ctx,logs):
    b=rows[-1]; target=pd.Timestamp(fast["target_market_date"])
    require(b["Date"]==target,"BASE and FAST target mismatch")
    v=fast["values"]
    score=pressure(b["VP"],v["MSP_MARKET"],v["MSP_CREDIT_CONTROL"],v["MSP_VOL"])
    # Reference only when a fully replayed actual market session exists in the previous month.
    prev_end=target.replace(day=1)-pd.Timedelta(days=1)
    rmonth=prev_end.to_period("M")
    bydate={x["Date"]:x for x in rows}
    previous=[x for x in ctx["rows"] if x["Date"].to_period("M")==rmonth and x["Date"] in bydate]
    ref=None
    if previous:
        p=previous[-1]; old=bydate[p["Date"]]
        ps=pressure(old["VP"],p["MSP_MARKET"],p["MSP_CREDIT_CONTROL"],p["MSP_VOL"])
        ref={"reference_date":str(p["Date"].date()),"score":ps,"classification":classify(ps),"vp_source":METHOD}
    return {"schema":SCHEMA,"runtime_revision":REVISION,"target_market_date":str(target.date()),
      "generated_utc":utcnow(),"authority":"DIAGNOSTIC_ONLY / NO_PORTFOLIO_ACTION",
      "base_policy":{"base_data_date":str(target.date()),"base_staleness_calendar_days":0,
                     "status":"CURRENT","base_valid_for_management":False,"diagnostic_model":METHOD,
                     "original_online_parity":"NOT_VERIFIED"},
      "base":{"REGIME":int(b["BASE_REGIME"]),"REGIME_NAME":REGIMES[int(b["BASE_REGIME"])],
              "VP":float(b["VP"]),"MSP":float(b["MSP"]),"SOURCE_NOTE":METHOD,
              "components":{k:b[k] for k in ("VP_VALUATION","VP_CURVE","VP_CREDITCYCLE","N_NFCI","BASE_MSP_VOL","BASE_MSP_CREDIT","BASE_MSP_MARKET","MSP_D20")}},
      "fast_action":v,
      "risk_pressure":{"score":score,"classification":classify(score),"month_end_reference":ref,
                       "delta_vs_month_end":score-ref["score"] if ref else None,"weights":WEIGHTS,
                       "method":"V6_DIAGNOSTIC_COMPOSITE","action_authority":"NONE",
                       "note":"Nur Diagnose; keine Crashwahrscheinlichkeit."},
      "assets":{"boom_bust_image_url":IMAGE},"operating_mode":v["MODE"],
      "clean3f_vs_sentinel_70_75":fast.get("clean3f_vs_sentinel_70_75"),
      "source_checks":{**fast["source_checks"],"BASE_macro":logs,"BASE_source_dates":b["source_dates"],
         "BASE_VIX":"Cboe daily actual observations; native percentile since 1990",
         "history_policy":"Current-vintage retrospective replay; no historical PIT or original production parity claim"}}

def blocked(reason,target=None):
    return {"schema":SCHEMA,"runtime_revision":REVISION,"generated_utc":utcnow(),
       "authority":"DIAGNOSTIC_ONLY / NO_PORTFOLIO_ACTION",
       "target_market_date":str(target.date()) if target is not None else None,
       "base_policy":{"base_data_date":None,"base_staleness_calendar_days":None,"status":"DATA_BLOCKED",
                      "base_valid_for_management":False},
       "base":None,"fast_action":None,"risk_pressure":None,"assets":{"boom_bust_image_url":IMAGE},
       "error":reason,"operating_mode":"DATA_BLOCKED"}

def safe_error(exc):
    import re
    msg=str(exc)
    key=os.environ.get("FRED_API_KEY","")
    if key:msg=msg.replace(key,"[REDACTED]")
    msg=re.sub(r"(?i)(api_key=)[^&\s]+",r"\1[REDACTED]",msg)
    return type(exc).__name__+": "+msg[:300]

def publish(result):
    p=ROOT/"docs/latest_full_risk_snapshot.json"; tmp=p.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    tmp.replace(p)
    md=ROOT/"docs/latest_full_risk_snapshot.md"
    if result["base_policy"]["status"]!="CURRENT":
        md.write_text("# IVY11 Markt-Regime – DATA_BLOCKED\n\n"+result["error"]+"\n",encoding="utf-8")
    else:
        b=result["base"]; f=result["fast_action"]; rp=result["risk_pressure"]
        lines=["# IVY11 – Markt-Regime-Diagnose",f"Marktdatum: {result['target_market_date']}",
               f"BASE: {b['REGIME']}/7 – {b['REGIME_NAME']}; VP {b['VP']:.2f}; MSP {b['MSP']:.2f}",
               "Rekonstruiertes BASE-Modell; historische Echtzeit-Parität nicht bestätigt.","## FAST"]
        lines += [f"- {k}: {v}" for k,v in f.items()]
        lines += [f"## Risk Pressure: {rp['score']:.2f}/100 – {rp['classification']}",IMAGE,
                  "Nur Diagnose; keine Änderung der IVY-Gewichte."]
        md.write_text("\n\n".join(lines)+"\n",encoding="utf-8")

def main():
    target=None
    try:
        sessions=expected_sessions();target=sessions[-1]
        fast,ctx=fast_module.main(["--target-date",str(target.date())])
        check_fast(fast,ctx,sessions)
        with tempfile.TemporaryDirectory() as d:
            tmp=Path(d)
            gu,hi,he,bis,online=load_sources(ROOT/"base-parity-research-bundle.zip",tmp)
            slow,logs=acquire_macro(hi,bis,online)
            hg=pd.read_csv(tmp/"HG_original.csv",parse_dates=["Date"]).set_index("Date")
            kernel=he.BaseV3LiveKernel.from_seed_file(tmp/"HF_rekonstruktion.json")
            rows=replay(target,ctx,slow,hg,gu,hi,kernel)
            result=build_snapshot(fast,rows,ctx,logs)
        publish(result)
        print("CURRENT",result["target_market_date"],result["base"]["REGIME"])
        return 0
    except Exception as exc:
        result=blocked(safe_error(exc),target)
        publish(result); print("DATA_BLOCKED:",result["error"])
        return 1

if __name__=="__main__":
    sys.exit(main())
