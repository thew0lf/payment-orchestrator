import type { components } from "@/lib/api/schema";

type S = components["schemas"];
export type Payment = S["Payment"];
export type Attempt = S["PaymentAttempt"];
export type Refund = S["Refund"];
export type MerchantAccount = S["MerchantAccount"];
export type Decision = S["RoutingDecision"];
export type Payout = S["Payout"];
export type Endpoint = S["WebhookEndpoint"];
export type Delivery = S["WebhookDelivery"];
export type BankingDay = S["BankingDay"];

export type Page<K extends string, T> = { [key in K]: T[] } & { nextPageToken?: string; totalSize: number };
export type Rule = S["Rule"];
export type AlertGroup = S["AlertGroup"];
export type Event = S["Event"];
export type Case = S["Case"];
