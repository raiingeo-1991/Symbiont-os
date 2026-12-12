import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pgi.analysis.decision import EvidenceDecisionEngine,DecisionClass
class T(unittest.TestCase):
 def setUp(self): self.e=EvidenceDecisionEngine()
 def ev(self,k='RUNTIME_EVENT',h='sha256:abc'): return [{'evidence_id':'ev1','source_kind':k,'source_ref':'journal:event-1','source_version':'abc123','content_hash':h}]
 def c(self,**kw):
  x={'claim_id':'c1','statement':'event occurred','claim_type':'observation','evidence_ids':['ev1'],'reproducible':True}; x.update(kw); return x
 def test_runtime_observed(self): self.assertEqual(self.e.classify([self.c()],self.ev()).decisions[0].classification,DecisionClass.OBSERVED_FACT)
 def test_explicit_forecast(self): self.assertEqual(self.e.classify([self.c(claim_type='forecast')],self.ev()).decisions[0].classification,DecisionClass.FORECAST)
 def test_predictive_source(self): self.assertEqual(self.e.classify([self.c()],self.ev('PREDICTIVE_MODEL')).decisions[0].classification,DecisionClass.FORECAST)
 def test_no_layer_unknown(self): self.assertEqual(self.e.classify([self.c()],None).decisions[0].classification,DecisionClass.UNKNOWN)
 def test_no_link_unknown(self): self.assertEqual(self.e.classify([self.c(evidence_ids=[])],self.ev()).decisions[0].classification,DecisionClass.UNKNOWN)
 def test_missing_id_unknown(self): self.assertEqual(self.e.classify([self.c(evidence_ids=['x'])],self.ev()).decisions[0].classification,DecisionClass.UNKNOWN)
 def test_hypothesis(self): self.assertEqual(self.e.classify([self.c(claim_type='hypothesis')],self.ev()).decisions[0].classification,DecisionClass.HYPOTHESIS)
 def test_static_not_runtime_fact(self): self.assertEqual(self.e.classify([self.c(claim_type='dependency')],self.ev('STATIC_ANALYSIS')).decisions[0].classification,DecisionClass.HYPOTHESIS)
 def test_other_review(self): self.assertEqual(self.e.classify([self.c()],self.ev('OTHER')).decisions[0].classification,DecisionClass.REVIEW_REQUIRED)
 def test_hash_deterministic(self): self.assertEqual(self.e.classify([self.c()],self.ev()).sha256,self.e.classify([self.c()],self.ev()).sha256)
 def test_input_order_stable(self):
  c2={'claim_id':'c2','statement':'maybe','claim_type':'forecast'}
  self.assertEqual(self.e.classify([self.c(),c2],self.ev()).sha256,self.e.classify([c2,self.c()],self.ev()).sha256)
 def test_missing_hash_disclosed(self):
  r=self.e.classify([self.c()],self.ev(h=None)); self.assertTrue(any('Content hash missing' in x for x in r.decisions[0].reasons))
if __name__=='__main__': unittest.main()
