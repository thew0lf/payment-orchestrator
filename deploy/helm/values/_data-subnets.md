The `egressCidrs` in the values files are subnets of `infra/terraform/modules/aws-network` with its
default VPC CIDR, `10.40.0.0/16`, split into /20 subnets:

| Tier | /20 subnets |
|---|---|
| App | 3 to 5 |
| Data | 6 to 8 |
| PCI | 9 to 11 |

An environment with another CIDR overrides them with `--set-json` from `tofu output`.
