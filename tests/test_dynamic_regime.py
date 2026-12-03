import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
import IVY11_GRRM_V1_build_full_risk_snapshot as m

class DynamicRegime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.tmp.name)
        cls.gu,cls.hi,cls.he,_,_=m.load_sources(ROOT/"base-parity-research-bundle.zip",cls.path)
        cls.hg=pd.read_csv(cls.path/"HG_original.csv",parse_dates=["Date"]).set_index("Date")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_historical_reconstruction(self):
        k=self.he.BaseV3LiveKernel(prev_regime=5,fallrun=0)
        self.assertEqual(len(self.hg),9287)
        for r in self.hg.itertuples():
            z=k.update(r.MSP_MARKET,r.MSP_CREDIT_CONTROL,r.N_NFCI,r.MSP_VOL,
                r.VP_VALUATION,r.VP_CURVE,r.VP_CREDITCYCLE,r.MACRO_CONFIRM,r.MSP_D20)
            self.assertEqual(z["BASE_REGIME"],int(r.BASE_V3_REGIME))
            self.assertAlmostEqual(z["VP"],r.VP,places=10)
            self.assertAlmostEqual(z["MSP"],r.MSP,places=10)
        self.assertEqual((k.prev_regime,k.fallrun),(4,0))

    def fixture(self):
        # Synthetic post-anchor prices and macro observations, NOT real market results.
        days=pd.bdate_range("1990-01-02","2026-10-06")
        equity=pd.Series(np.linspace(100,300,len(days)),index=days)
        vix=pd.DataFrame({"Date":days,"VIX":np.linspace(10,35,len(days))})
        baa=pd.DataFrame({"Date":days,"BAA10Y":np.linspace(1,3,len(days))})
        aaa=pd.DataFrame({"Date":days,"AAA10Y":np.linspace(.5,2,len(days))})
        target=pd.Timestamp("2026-10-06")
        rows=[{"Date":d,"MSP_MARKET":50.,"MSP_CREDIT_CONTROL":60.,"MSP_VOL":70.}
            for d in pd.bdate_range("2026-10-05",target)]
        ctx={"equity":equity,"vix":vix,"baa":baa,"aaa":aaa,"rows":rows,
             "spy":pd.DataFrame({"Date":days})}
        slow={}
        for name,(policy,_) in m.SLOW.items():
            if policy=="DAILY": dates=days
            elif policy=="NFCI":dates=pd.date_range("1990-01-05",target,freq="W-FRI")
            elif policy=="MONTHLY35":dates=pd.date_range("1990-01-31",target,freq="ME")
            else: dates=pd.date_range("1990-03-31",target,freq="QE")
            val=np.linspace(1,4,len(dates))
            frame=pd.DataFrame({"Date":dates,"value":val})
            if policy=="QUARTERLY120":
                frame["Period"]=dates.to_period("Q").astype(str)
            slow[name]=self.hi.stamp_available(frame,policy)
        f={"target_market_date":str(target.date()),"values":{"MSP_MARKET":50.,
            "MSP_CREDIT_CONTROL":60.,"MSP_VOL":70.,"MODE":"NORMAL MODE"},
            "source_checks":{}}
        return target,ctx,slow,f

    def replay(self,target,ctx,slow):
        k=self.he.BaseV3LiveKernel.from_seed_file(self.path/"HF_rekonstruktion.json")
        return m.replay(target,ctx,slow,self.hg,self.gu,self.hi,k)

    def test_dynamic_data_changes_vp_and_pressure(self):
        target,ctx,slow,f=self.fixture()
        self.assertEqual(m.check_fast(f,ctx,pd.bdate_range(m.ANCHOR,target)),target)
        rows=self.replay(target,ctx,slow)
        self.assertEqual(len(rows),2)
        old=m.build_snapshot(f,rows,ctx,[])
        x=slow["T10Y3M"].copy()
        x.loc[x.obs_date==target,"value"]=-99.
        slow["T10Y3M"]=x
        new=m.build_snapshot(f,self.replay(target,ctx,slow),ctx,[])
        self.assertNotEqual(old["base"]["VP"],new["base"]["VP"])
        self.assertNotEqual(old["risk_pressure"]["score"],new["risk_pressure"]["score"])
        self.assertEqual(new["base_policy"]["base_data_date"],str(target.date()))
        self.assertEqual(new["base_policy"]["base_staleness_calendar_days"],0)
        self.assertAlmostEqual(new["risk_pressure"]["score"],.45*new["base"]["VP"]+.25*50+.20*60+.10*70)
        self.assertIsNone(new["risk_pressure"]["month_end_reference"])
        self.assertFalse(new["base_policy"]["base_valid_for_management"])

    def test_missing_data_blocks(self):
        target,ctx,slow,f=self.fixture()
        slow["T10Y3M"]=slow["T10Y3M"].iloc[:10]
        with self.assertRaises(ValueError):
            self.replay(target,ctx,slow)
        result=m.blocked("test",target)
        self.assertIsNone(result["base"])
        self.assertIsNone(result["risk_pressure"])
        self.assertEqual(result["base_policy"]["status"],"DATA_BLOCKED")
        with self.assertRaises(ValueError):
            m.check_fast(f,ctx,pd.bdate_range(m.ANCHOR,target+pd.offsets.BDay(1)))

    def test_fast_missing_session_blocks(self):
        target,ctx,slow,f=self.fixture()
        ctx["rows"]=ctx["rows"][1:]
        with self.assertRaises(ValueError):
            m.check_fast(f,ctx,pd.bdate_range(m.ANCHOR,target))

    def test_pressure_bounds(self):
        self.assertEqual(m.pressure(0,0,0,0),0)
        self.assertAlmostEqual(m.pressure(100,100,100,100),100)
        for bad in (float("nan"),-1,101):
            with self.assertRaises(ValueError): m.pressure(bad,0,0,0)

    def test_published_snapshot_is_valid_json(self):
        target,ctx,slow,fast=self.fixture()
        current=m.build_snapshot(fast,self.replay(target,ctx,slow),ctx,[])
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            docs=root/"docs"
            docs.mkdir()
            with patch.object(m,"ROOT",root):
                for expected in [current,m.blocked("test",target)]:
                    with self.subTest(status=expected["base_policy"]["status"]):
                        m.publish(expected)
                        snapshot=docs/"latest_full_risk_snapshot.json"
                        self.assertEqual(json.loads(snapshot.read_text(encoding="utf-8")),expected)
                        self.assertIn("\n\n",(docs/"latest_full_risk_snapshot.md").read_text(encoding="utf-8"))

if __name__=="__main__":
    unittest.main()
