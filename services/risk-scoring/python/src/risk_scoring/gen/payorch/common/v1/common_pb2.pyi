import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class PaymentMethodType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    PAYMENT_METHOD_TYPE_UNSPECIFIED: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_CARD: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_ACH_DEBIT: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_PAYPAL: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_APPLE_PAY: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_GOOGLE_PAY: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_BOLETO: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_IDEAL: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_BANK_REDIRECT: _ClassVar[PaymentMethodType]
    PAYMENT_METHOD_TYPE_AMAZON_PAY: _ClassVar[PaymentMethodType]

class Rail(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RAIL_UNSPECIFIED: _ClassVar[Rail]
    RAIL_CARD: _ClassVar[Rail]
    RAIL_ACH_STANDARD: _ClassVar[Rail]
    RAIL_ACH_SAME_DAY: _ClassVar[Rail]
    RAIL_RTP: _ClassVar[Rail]
    RAIL_FEDNOW: _ClassVar[Rail]
    RAIL_PUSH_TO_CARD: _ClassVar[Rail]
    RAIL_WIRE: _ClassVar[Rail]
    RAIL_WALLET: _ClassVar[Rail]
    RAIL_LOCAL: _ClassVar[Rail]
    RAIL_CRYPTO_RESERVED: _ClassVar[Rail]

class AttemptKind(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    ATTEMPT_KIND_UNSPECIFIED: _ClassVar[AttemptKind]
    ATTEMPT_KIND_INITIAL: _ClassVar[AttemptKind]
    ATTEMPT_KIND_TRIAL: _ClassVar[AttemptKind]
    ATTEMPT_KIND_REBILL: _ClassVar[AttemptKind]
    ATTEMPT_KIND_REATTEMPT: _ClassVar[AttemptKind]
    ATTEMPT_KIND_SALVAGE: _ClassVar[AttemptKind]

class CardBrand(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    CARD_BRAND_UNSPECIFIED: _ClassVar[CardBrand]
    CARD_BRAND_VISA: _ClassVar[CardBrand]
    CARD_BRAND_MASTERCARD: _ClassVar[CardBrand]
    CARD_BRAND_AMEX: _ClassVar[CardBrand]
    CARD_BRAND_DISCOVER: _ClassVar[CardBrand]
    CARD_BRAND_JCB: _ClassVar[CardBrand]
    CARD_BRAND_DINERS: _ClassVar[CardBrand]
    CARD_BRAND_UNIONPAY: _ClassVar[CardBrand]

class TokenScope(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    TOKEN_SCOPE_UNSPECIFIED: _ClassVar[TokenScope]
    TOKEN_SCOPE_PROCESSOR: _ClassVar[TokenScope]
    TOKEN_SCOPE_THIRD_PARTY_VAULT: _ClassVar[TokenScope]
    TOKEN_SCOPE_PLATFORM_VAULT: _ClassVar[TokenScope]
    TOKEN_SCOPE_NETWORK: _ClassVar[TokenScope]
    TOKEN_SCOPE_WALLET: _ClassVar[TokenScope]

class DeclineCategory(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    DECLINE_CATEGORY_UNSPECIFIED: _ClassVar[DeclineCategory]
    DECLINE_CATEGORY_SOFT: _ClassVar[DeclineCategory]
    DECLINE_CATEGORY_HARD: _ClassVar[DeclineCategory]
    DECLINE_CATEGORY_TECHNICAL: _ClassVar[DeclineCategory]

class DeclineCode(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    DECLINE_CODE_UNSPECIFIED: _ClassVar[DeclineCode]
    DECLINE_CODE_INSUFFICIENT_FUNDS: _ClassVar[DeclineCode]
    DECLINE_CODE_DO_NOT_HONOR: _ClassVar[DeclineCode]
    DECLINE_CODE_EXPIRED_CARD: _ClassVar[DeclineCode]
    DECLINE_CODE_INVALID_CARD: _ClassVar[DeclineCode]
    DECLINE_CODE_LOST_OR_STOLEN: _ClassVar[DeclineCode]
    DECLINE_CODE_PICKUP_CARD: _ClassVar[DeclineCode]
    DECLINE_CODE_FRAUD_SUSPECTED: _ClassVar[DeclineCode]
    DECLINE_CODE_LIMIT_EXCEEDED: _ClassVar[DeclineCode]
    DECLINE_CODE_AUTHENTICATION_REQUIRED: _ClassVar[DeclineCode]
    DECLINE_CODE_RESTRICTED_CARD: _ClassVar[DeclineCode]
    DECLINE_CODE_CLOSED_ACCOUNT: _ClassVar[DeclineCode]
    DECLINE_CODE_INVALID_AMOUNT: _ClassVar[DeclineCode]
    DECLINE_CODE_CURRENCY_NOT_SUPPORTED: _ClassVar[DeclineCode]
    DECLINE_CODE_DUPLICATE_TRANSACTION: _ClassVar[DeclineCode]
    DECLINE_CODE_ISSUER_UNAVAILABLE: _ClassVar[DeclineCode]
    DECLINE_CODE_PROCESSOR_UNAVAILABLE: _ClassVar[DeclineCode]
    DECLINE_CODE_TRY_AGAIN_LATER: _ClassVar[DeclineCode]
    DECLINE_CODE_INVALID_REQUEST: _ClassVar[DeclineCode]
    DECLINE_CODE_REVOCATION_OF_AUTHORIZATION: _ClassVar[DeclineCode]
    DECLINE_CODE_OTHER: _ClassVar[DeclineCode]

class RetryAdvice(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RETRY_ADVICE_UNSPECIFIED: _ClassVar[RetryAdvice]
    RETRY_ADVICE_CASCADE: _ClassVar[RetryAdvice]
    RETRY_ADVICE_RETRY_LATER: _ClassVar[RetryAdvice]
    RETRY_ADVICE_DO_NOT_RETRY: _ClassVar[RetryAdvice]
    RETRY_ADVICE_CUSTOMER_ACTION: _ClassVar[RetryAdvice]
PAYMENT_METHOD_TYPE_UNSPECIFIED: PaymentMethodType
PAYMENT_METHOD_TYPE_CARD: PaymentMethodType
PAYMENT_METHOD_TYPE_ACH_DEBIT: PaymentMethodType
PAYMENT_METHOD_TYPE_PAYPAL: PaymentMethodType
PAYMENT_METHOD_TYPE_APPLE_PAY: PaymentMethodType
PAYMENT_METHOD_TYPE_GOOGLE_PAY: PaymentMethodType
PAYMENT_METHOD_TYPE_BOLETO: PaymentMethodType
PAYMENT_METHOD_TYPE_IDEAL: PaymentMethodType
PAYMENT_METHOD_TYPE_BANK_REDIRECT: PaymentMethodType
PAYMENT_METHOD_TYPE_AMAZON_PAY: PaymentMethodType
RAIL_UNSPECIFIED: Rail
RAIL_CARD: Rail
RAIL_ACH_STANDARD: Rail
RAIL_ACH_SAME_DAY: Rail
RAIL_RTP: Rail
RAIL_FEDNOW: Rail
RAIL_PUSH_TO_CARD: Rail
RAIL_WIRE: Rail
RAIL_WALLET: Rail
RAIL_LOCAL: Rail
RAIL_CRYPTO_RESERVED: Rail
ATTEMPT_KIND_UNSPECIFIED: AttemptKind
ATTEMPT_KIND_INITIAL: AttemptKind
ATTEMPT_KIND_TRIAL: AttemptKind
ATTEMPT_KIND_REBILL: AttemptKind
ATTEMPT_KIND_REATTEMPT: AttemptKind
ATTEMPT_KIND_SALVAGE: AttemptKind
CARD_BRAND_UNSPECIFIED: CardBrand
CARD_BRAND_VISA: CardBrand
CARD_BRAND_MASTERCARD: CardBrand
CARD_BRAND_AMEX: CardBrand
CARD_BRAND_DISCOVER: CardBrand
CARD_BRAND_JCB: CardBrand
CARD_BRAND_DINERS: CardBrand
CARD_BRAND_UNIONPAY: CardBrand
TOKEN_SCOPE_UNSPECIFIED: TokenScope
TOKEN_SCOPE_PROCESSOR: TokenScope
TOKEN_SCOPE_THIRD_PARTY_VAULT: TokenScope
TOKEN_SCOPE_PLATFORM_VAULT: TokenScope
TOKEN_SCOPE_NETWORK: TokenScope
TOKEN_SCOPE_WALLET: TokenScope
DECLINE_CATEGORY_UNSPECIFIED: DeclineCategory
DECLINE_CATEGORY_SOFT: DeclineCategory
DECLINE_CATEGORY_HARD: DeclineCategory
DECLINE_CATEGORY_TECHNICAL: DeclineCategory
DECLINE_CODE_UNSPECIFIED: DeclineCode
DECLINE_CODE_INSUFFICIENT_FUNDS: DeclineCode
DECLINE_CODE_DO_NOT_HONOR: DeclineCode
DECLINE_CODE_EXPIRED_CARD: DeclineCode
DECLINE_CODE_INVALID_CARD: DeclineCode
DECLINE_CODE_LOST_OR_STOLEN: DeclineCode
DECLINE_CODE_PICKUP_CARD: DeclineCode
DECLINE_CODE_FRAUD_SUSPECTED: DeclineCode
DECLINE_CODE_LIMIT_EXCEEDED: DeclineCode
DECLINE_CODE_AUTHENTICATION_REQUIRED: DeclineCode
DECLINE_CODE_RESTRICTED_CARD: DeclineCode
DECLINE_CODE_CLOSED_ACCOUNT: DeclineCode
DECLINE_CODE_INVALID_AMOUNT: DeclineCode
DECLINE_CODE_CURRENCY_NOT_SUPPORTED: DeclineCode
DECLINE_CODE_DUPLICATE_TRANSACTION: DeclineCode
DECLINE_CODE_ISSUER_UNAVAILABLE: DeclineCode
DECLINE_CODE_PROCESSOR_UNAVAILABLE: DeclineCode
DECLINE_CODE_TRY_AGAIN_LATER: DeclineCode
DECLINE_CODE_INVALID_REQUEST: DeclineCode
DECLINE_CODE_REVOCATION_OF_AUTHORIZATION: DeclineCode
DECLINE_CODE_OTHER: DeclineCode
RETRY_ADVICE_UNSPECIFIED: RetryAdvice
RETRY_ADVICE_CASCADE: RetryAdvice
RETRY_ADVICE_RETRY_LATER: RetryAdvice
RETRY_ADVICE_DO_NOT_RETRY: RetryAdvice
RETRY_ADVICE_CUSTOMER_ACTION: RetryAdvice

class Money(_message.Message):
    __slots__ = ("amount_minor", "currency")
    AMOUNT_MINOR_FIELD_NUMBER: _ClassVar[int]
    CURRENCY_FIELD_NUMBER: _ClassVar[int]
    amount_minor: int
    currency: str
    def __init__(self, amount_minor: _Optional[int] = ..., currency: _Optional[str] = ...) -> None: ...

class TenantRef(_message.Message):
    __slots__ = ("tenant_id", "brand_id")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    BRAND_ID_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    brand_id: str
    def __init__(self, tenant_id: _Optional[str] = ..., brand_id: _Optional[str] = ...) -> None: ...

class RequestContext(_message.Message):
    __slots__ = ("tenant", "idempotency_key", "traceparent", "received_at")
    TENANT_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    TRACEPARENT_FIELD_NUMBER: _ClassVar[int]
    RECEIVED_AT_FIELD_NUMBER: _ClassVar[int]
    tenant: TenantRef
    idempotency_key: str
    traceparent: str
    received_at: _timestamp_pb2.Timestamp
    def __init__(self, tenant: _Optional[_Union[TenantRef, _Mapping]] = ..., idempotency_key: _Optional[str] = ..., traceparent: _Optional[str] = ..., received_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class PaymentMethodRef(_message.Message):
    __slots__ = ("type", "token", "token_scope", "card")
    TYPE_FIELD_NUMBER: _ClassVar[int]
    TOKEN_FIELD_NUMBER: _ClassVar[int]
    TOKEN_SCOPE_FIELD_NUMBER: _ClassVar[int]
    CARD_FIELD_NUMBER: _ClassVar[int]
    type: PaymentMethodType
    token: str
    token_scope: TokenScope
    card: CardFacts
    def __init__(self, type: _Optional[_Union[PaymentMethodType, str]] = ..., token: _Optional[str] = ..., token_scope: _Optional[_Union[TokenScope, str]] = ..., card: _Optional[_Union[CardFacts, _Mapping]] = ...) -> None: ...

class CardFacts(_message.Message):
    __slots__ = ("brand", "bin", "last4", "issuer_country", "funding", "exp_month", "exp_year", "fingerprint")
    BRAND_FIELD_NUMBER: _ClassVar[int]
    BIN_FIELD_NUMBER: _ClassVar[int]
    LAST4_FIELD_NUMBER: _ClassVar[int]
    ISSUER_COUNTRY_FIELD_NUMBER: _ClassVar[int]
    FUNDING_FIELD_NUMBER: _ClassVar[int]
    EXP_MONTH_FIELD_NUMBER: _ClassVar[int]
    EXP_YEAR_FIELD_NUMBER: _ClassVar[int]
    FINGERPRINT_FIELD_NUMBER: _ClassVar[int]
    brand: CardBrand
    bin: str
    last4: str
    issuer_country: str
    funding: str
    exp_month: int
    exp_year: int
    fingerprint: str
    def __init__(self, brand: _Optional[_Union[CardBrand, str]] = ..., bin: _Optional[str] = ..., last4: _Optional[str] = ..., issuer_country: _Optional[str] = ..., funding: _Optional[str] = ..., exp_month: _Optional[int] = ..., exp_year: _Optional[int] = ..., fingerprint: _Optional[str] = ...) -> None: ...

class Decline(_message.Message):
    __slots__ = ("category", "code", "advice", "raw_code", "raw_message", "network_advice_code")
    CATEGORY_FIELD_NUMBER: _ClassVar[int]
    CODE_FIELD_NUMBER: _ClassVar[int]
    ADVICE_FIELD_NUMBER: _ClassVar[int]
    RAW_CODE_FIELD_NUMBER: _ClassVar[int]
    RAW_MESSAGE_FIELD_NUMBER: _ClassVar[int]
    NETWORK_ADVICE_CODE_FIELD_NUMBER: _ClassVar[int]
    category: DeclineCategory
    code: DeclineCode
    advice: RetryAdvice
    raw_code: str
    raw_message: str
    network_advice_code: str
    def __init__(self, category: _Optional[_Union[DeclineCategory, str]] = ..., code: _Optional[_Union[DeclineCode, str]] = ..., advice: _Optional[_Union[RetryAdvice, str]] = ..., raw_code: _Optional[str] = ..., raw_message: _Optional[str] = ..., network_advice_code: _Optional[str] = ...) -> None: ...
