"""Conservative evidence-to-decision classification for PGI v1.6."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from enum import Enum
from typing import Any, Iterable, Mapping
import hashlib, json

class DecisionClass(str, Enum):
    OBSERVED_FACT="OBSERVED_FACT"; HYPOTHESIS="HYPOTHESIS"; FORECAST="FORECAST"; UNKNOWN="UNKNOWN"; REVIEW_REQUIRED="REVIEW_REQUIRED"
class SourceKind(str, Enum):
    RUNTIME_EVENT="RUNTIME_EVENT"; STATIC_ANALYSIS="STATIC_ANALYSIS"; PREDICTIVE_MODEL="PREDICTIVE_MODEL"; OWNER_INPUT="OWNER_INPUT"; OTHER="OTHER"
@dataclass(frozen=True)
class Evidence:
    evidence_id:str; source_kind:SourceKind; source_ref:str; source_version:str|None=None; content_hash:str|None=None; independently_verified:bool=False
    @classmethod
    def from_mapping(cls,v:Mapping[str,Any]):
        return cls(str(v['evidence_id']),SourceKind(str(v['source_kind'])),str(v.get('source_ref','')),v.get('source_version'),v.get('content_hash'),bool(v.get('independently_verified',False)))
@dataclass(frozen=True)
class Claim:
    claim_id:str; statement:str; claim_type:str; evidence_ids:tuple[str,...]=(); reproducible:bool=False
    @classmethod
    def from_mapping(cls,v:Mapping[str,Any]):
        return cls(str(v['claim_id']),str(v['statement']),str(v.get('claim_type','observation')).lower(),tuple(map(str,v.get('evidence_ids',()))),bool(v.get('reproducible',False)))
@dataclass(frozen=True)
class Decision:
    claim_id:str; classification:DecisionClass; statement:str; evidence_ids:tuple[str,...]; reasons:tuple[str,...]; owner_action_required:bool
    def to_dict(self):
        return {'claim_id':self.claim_id,'classification':self.classification.value,'statement':self.statement,'evidence_ids':list(self.evidence_ids),'reasons':list(self.reasons),'owner_action_required':self.owner_action_required}
@dataclass
class DecisionReport:
    decisions:list[Decision]; summary:dict[str,int]; sha256:str=''
    def to_dict(self):
        return {'schema':'pgi.evidence-decision-report.v1','decisions':[d.to_dict() for d in self.decisions],'summary':dict(sorted(self.summary.items())),'limitations':['Classification is limited to supplied evidence.','Predictions are never automatically promoted to facts.','No source, memory, SIS, permissions, or trust roots are modified.','Owner review remains necessary for consequential decisions.'],'sha256':self.sha256}
class EvidenceDecisionEngine:
    def classify(self,claims:Iterable[Mapping[str,Any]|Claim],evidence:Iterable[Mapping[str,Any]|Evidence]|None)->DecisionReport:
        supplied=evidence is not None
        evs=[x if isinstance(x,Evidence) else Evidence.from_mapping(x) for x in (evidence or [])]
        byid={e.evidence_id:e for e in evs}; out=[]
        for raw in claims:
            c=raw if isinstance(raw,Claim) else Claim.from_mapping(raw)
            linked=[byid[x] for x in c.evidence_ids if x in byid]; missing=[x for x in c.evidence_ids if x not in byid]; reasons=[]
            if c.claim_type in {'forecast','prediction','predicted'}:
                cls=DecisionClass.FORECAST; reasons.append('Explicitly predictive; not an established fact.')
            elif not supplied or not c.evidence_ids or missing:
                cls=DecisionClass.UNKNOWN
                if not supplied: reasons.append('Evidence layer was not supplied.')
                if not c.evidence_ids: reasons.append('No linked evidence identifiers.')
                if missing: reasons.append('Missing evidence identifiers: '+', '.join(missing))
            elif c.claim_type in {'hypothesis','suspected','suspicion'}:
                cls=DecisionClass.HYPOTHESIS; reasons.append('Explicit hypothesis or suspicion.')
            elif any(e.source_kind==SourceKind.PREDICTIVE_MODEL for e in linked):
                cls=DecisionClass.FORECAST; reasons.append('Predictive-model evidence cannot establish a fact.')
            elif any(e.source_kind==SourceKind.OTHER for e in linked):
                cls=DecisionClass.REVIEW_REQUIRED; reasons.append('Unspecified evidence source class.')
            elif c.claim_type in {'observation','fact','event'} and any(e.source_kind==SourceKind.RUNTIME_EVENT for e in linked):
                cls=DecisionClass.OBSERVED_FACT; reasons.append('Linked runtime-event evidence supports an observed event.')
                if not c.reproducible: reasons.append('Not declared reproducible; independently reproduced status is not established.')
            elif c.claim_type in {'analysis','static_finding','dependency'} and any(e.source_kind==SourceKind.STATIC_ANALYSIS for e in linked):
                cls=DecisionClass.HYPOTHESIS; reasons.append('Static analysis does not prove runtime execution.')
            elif c.claim_type in {'owner_decision','owner_input'} and any(e.source_kind==SourceKind.OWNER_INPUT for e in linked):
                cls=DecisionClass.REVIEW_REQUIRED; reasons.append('Owner input recorded; this engine does not execute or validate it.')
            else:
                cls=DecisionClass.REVIEW_REQUIRED; reasons.append('Evidence does not satisfy a conservative classification rule.')
            if any(not e.source_ref for e in linked): cls=DecisionClass.REVIEW_REQUIRED; reasons.append('Linked evidence lacks source reference.')
            if any(e.content_hash is None for e in linked): reasons.append('Content hash missing; integrity was not established here.')
            if any(e.source_version is None for e in linked): reasons.append('Source version missing.')
            out.append(Decision(c.claim_id,cls,c.statement,c.evidence_ids,tuple(reasons),cls!=DecisionClass.OBSERVED_FACT))
        out.sort(key=lambda d:d.claim_id); counts={}
        for d in out: counts[d.classification.value]=counts.get(d.classification.value,0)+1
        report=DecisionReport(out,counts); canonical=json.dumps(report.to_dict(),sort_keys=True,separators=(',',':'),ensure_ascii=False); report.sha256=hashlib.sha256(canonical.encode()).hexdigest(); return report
