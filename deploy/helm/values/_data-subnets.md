The `egressCidrs` in the values files are subnets of `infra/terraform/modules/aws-network` with
its default VPC CIDR 10.40.0.0/16 (/20 split: app 3 to 5, data 6 to 8, PCI 9 to 11). An
environment with another CIDR overrides them with `--set-json` from `tofu output`.
