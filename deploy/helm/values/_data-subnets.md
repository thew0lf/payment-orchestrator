The `egressCidrs` below are the data subnets of `infra/terraform/modules/aws-network` with its
default VPC CIDR 10.40.0.0/16 (subnets 6 to 8 of the /20 split). An environment with another
CIDR overrides them with `--set-json` from `tofu output`.
