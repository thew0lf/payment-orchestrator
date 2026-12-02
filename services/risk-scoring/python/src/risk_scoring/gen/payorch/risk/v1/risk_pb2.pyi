import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from payorch.common.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class RiskDecision(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RISK_DECISION_UNSPECIFIED: _ClassVar[RiskDecision]
    RISK_DECISION_APPROVE: _ClassVar[RiskDecision]
    RISK_DECISION_REVIEW: _ClassVar[RiskDecision]
    RISK_DECISION_STEP_UP: _ClassVar[RiskDecision]
    RISK_DECISION_DECLINE: _ClassVar[RiskDecision]

class ThreeDsOutcome(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    THREE_DS_OUTCOME_UNSPECIFIED: _ClassVar[ThreeDsOutcome]
    THREE_DS_OUTCOME_NOT_ATTEMPTED: _ClassVar[ThreeDsOutcome]
    THREE_DS_OUTCOME_AUTHENTICATED: _ClassVar[ThreeDsOutcome]
    THREE_DS_OUTCOME_ATTEMPTED: _ClassVar[ThreeDsOutcome]
    THREE_DS_OUTCOME_FAILED: _ClassVar[ThreeDsOutcome]
    THREE_DS_OUTCOME_UNAVAILABLE: _ClassVar[ThreeDsOutcome]
    THREE_DS_OUTCOME_REJECTED: _ClassVar[ThreeDsOutcome]
RISK_DECISION_UNSPECIFIED: RiskDecision
RISK_DECISION_APPROVE: RiskDecision
RISK_DECISION_REVIEW: RiskDecision
RISK_DECISION_STEP_UP: RiskDecision
RISK_DECISION_DECLINE: RiskDecision
THREE_DS_OUTCOME_UNSPECIFIED: ThreeDsOutcome
THREE_DS_OUTCOME_NOT_ATTEMPTED: ThreeDsOutcome
THREE_DS_OUTCOME_AUTHENTICATED: ThreeDsOutcome
THREE_DS_OUTCOME_ATTEMPTED: ThreeDsOutcome
THREE_DS_OUTCOME_FAILED: ThreeDsOutcome
THREE_DS_OUTCOME_UNAVAILABLE: ThreeDsOutcome
THREE_DS_OUTCOME_REJECTED: ThreeDsOutcome

class ScoreRequest(_message.Message):
    __slots__ = ("context", "payment_id", "amount", "payment_method", "customer_id", "email_hash", "ip_address", "billing_country", "billing_address_hash", "device_fingerprint", "attempt_kind", "signals", "network")
    class SignalsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_ID_FIELD_NUMBER: _ClassVar[int]
    AMOUNT_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_METHOD_FIELD_NUMBER: _ClassVar[int]
    CUSTOMER_ID_FIELD_NUMBER: _ClassVar[int]
    EMAIL_HASH_FIELD_NUMBER: _ClassVar[int]
    IP_ADDRESS_FIELD_NUMBER: _ClassVar[int]
    BILLING_COUNTRY_FIELD_NUMBER: _ClassVar[int]
    BILLING_ADDRESS_HASH_FIELD_NUMBER: _ClassVar[int]
    DEVICE_FINGERPRINT_FIELD_NUMBER: _ClassVar[int]
    ATTEMPT_KIND_FIELD_NUMBER: _ClassVar[int]
    SIGNALS_FIELD_NUMBER: _ClassVar[int]
    NETWORK_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.RequestContext
    payment_id: str
    amount: _common_pb2.Money
    payment_method: _common_pb2.PaymentMethodRef
    customer_id: str
    email_hash: str
    ip_address: str
    billing_country: str
    billing_address_hash: str
    device_fingerprint: str
    attempt_kind: _common_pb2.AttemptKind
    signals: _containers.ScalarMap[str, str]
    network: NetworkSignals
    def __init__(self, context: _Optional[_Union[_common_pb2.RequestContext, _Mapping]] = ..., payment_id: _Optional[str] = ..., amount: _Optional[_Union[_common_pb2.Money, _Mapping]] = ..., payment_method: _Optional[_Union[_common_pb2.PaymentMethodRef, _Mapping]] = ..., customer_id: _Optional[str] = ..., email_hash: _Optional[str] = ..., ip_address: _Optional[str] = ..., billing_country: _Optional[str] = ..., billing_address_hash: _Optional[str] = ..., device_fingerprint: _Optional[str] = ..., attempt_kind: _Optional[_Union[_common_pb2.AttemptKind, str]] = ..., signals: _Optional[_Mapping[str, str]] = ..., network: _Optional[_Union[NetworkSignals, _Mapping]] = ...) -> None: ...

class NetworkSignals(_message.Message):
    __slots__ = ("three_ds", "eci", "avs_result", "cvv_result", "network_token", "wallet")
    THREE_DS_FIELD_NUMBER: _ClassVar[int]
    ECI_FIELD_NUMBER: _ClassVar[int]
    AVS_RESULT_FIELD_NUMBER: _ClassVar[int]
    CVV_RESULT_FIELD_NUMBER: _ClassVar[int]
    NETWORK_TOKEN_FIELD_NUMBER: _ClassVar[int]
    WALLET_FIELD_NUMBER: _ClassVar[int]
    three_ds: ThreeDsOutcome
    eci: str
    avs_result: str
    cvv_result: str
    network_token: bool
    wallet: str
    def __init__(self, three_ds: _Optional[_Union[ThreeDsOutcome, str]] = ..., eci: _Optional[str] = ..., avs_result: _Optional[str] = ..., cvv_result: _Optional[str] = ..., network_token: _Optional[bool] = ..., wallet: _Optional[str] = ...) -> None: ...

class ScoreResponse(_message.Message):
    __slots__ = ("decision", "score", "model_version", "rule_hits", "contributions", "latency_ms", "rules_only", "evaluated_at")
    DECISION_FIELD_NUMBER: _ClassVar[int]
    SCORE_FIELD_NUMBER: _ClassVar[int]
    MODEL_VERSION_FIELD_NUMBER: _ClassVar[int]
    RULE_HITS_FIELD_NUMBER: _ClassVar[int]
    CONTRIBUTIONS_FIELD_NUMBER: _ClassVar[int]
    LATENCY_MS_FIELD_NUMBER: _ClassVar[int]
    RULES_ONLY_FIELD_NUMBER: _ClassVar[int]
    EVALUATED_AT_FIELD_NUMBER: _ClassVar[int]
    decision: RiskDecision
    score: float
    model_version: str
    rule_hits: _containers.RepeatedCompositeFieldContainer[RuleHit]
    contributions: _containers.RepeatedCompositeFieldContainer[Contribution]
    latency_ms: int
    rules_only: bool
    evaluated_at: _timestamp_pb2.Timestamp
    def __init__(self, decision: _Optional[_Union[RiskDecision, str]] = ..., score: _Optional[float] = ..., model_version: _Optional[str] = ..., rule_hits: _Optional[_Iterable[_Union[RuleHit, _Mapping]]] = ..., contributions: _Optional[_Iterable[_Union[Contribution, _Mapping]]] = ..., latency_ms: _Optional[int] = ..., rules_only: _Optional[bool] = ..., evaluated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class RuleHit(_message.Message):
    __slots__ = ("rule_id", "rule_version", "action", "reason")
    RULE_ID_FIELD_NUMBER: _ClassVar[int]
    RULE_VERSION_FIELD_NUMBER: _ClassVar[int]
    ACTION_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    rule_id: str
    rule_version: int
    action: RiskDecision
    reason: str
    def __init__(self, rule_id: _Optional[str] = ..., rule_version: _Optional[int] = ..., action: _Optional[_Union[RiskDecision, str]] = ..., reason: _Optional[str] = ...) -> None: ...

class Contribution(_message.Message):
    __slots__ = ("feature", "weight")
    FEATURE_FIELD_NUMBER: _ClassVar[int]
    WEIGHT_FIELD_NUMBER: _ClassVar[int]
    feature: str
    weight: float
    def __init__(self, feature: _Optional[str] = ..., weight: _Optional[float] = ...) -> None: ...

class ReportLabelRequest(_message.Message):
    __slots__ = ("context", "payment_id", "label", "source", "occurred_at")
    class Label(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        LABEL_UNSPECIFIED: _ClassVar[ReportLabelRequest.Label]
        LABEL_GOOD: _ClassVar[ReportLabelRequest.Label]
        LABEL_CHARGEBACK_FRAUD: _ClassVar[ReportLabelRequest.Label]
        LABEL_CHARGEBACK_OTHER: _ClassVar[ReportLabelRequest.Label]
        LABEL_FRAUD_REPORT: _ClassVar[ReportLabelRequest.Label]
        LABEL_REFUNDED_SUSPICIOUS: _ClassVar[ReportLabelRequest.Label]
    LABEL_UNSPECIFIED: ReportLabelRequest.Label
    LABEL_GOOD: ReportLabelRequest.Label
    LABEL_CHARGEBACK_FRAUD: ReportLabelRequest.Label
    LABEL_CHARGEBACK_OTHER: ReportLabelRequest.Label
    LABEL_FRAUD_REPORT: ReportLabelRequest.Label
    LABEL_REFUNDED_SUSPICIOUS: ReportLabelRequest.Label
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_ID_FIELD_NUMBER: _ClassVar[int]
    LABEL_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    OCCURRED_AT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.RequestContext
    payment_id: str
    label: ReportLabelRequest.Label
    source: str
    occurred_at: _timestamp_pb2.Timestamp
    def __init__(self, context: _Optional[_Union[_common_pb2.RequestContext, _Mapping]] = ..., payment_id: _Optional[str] = ..., label: _Optional[_Union[ReportLabelRequest.Label, str]] = ..., source: _Optional[str] = ..., occurred_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class ReportLabelResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...
