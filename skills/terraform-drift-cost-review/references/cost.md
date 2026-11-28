# Cost rules of thumb (verify amounts with a pricing tool)

These are relative signals for review conversations, not prices.

| Signal | Why it matters |
| --- | --- |
| NAT gateway created | Always-on hourly charge plus per-GB processing; one per AZ multiplies it. Non-prod often needs one, or none (VPC endpoints, IPv6 egress-only). |
| Load balancer created | Hourly charge plus capacity units, even when idle. |
| Elastic / static public IP | Public IPv4 addresses are billed by several clouds, attached or not. |
| Instance size step (large -> xlarge -> 2xlarge) | Each step roughly doubles vCPU, memory and price within a family. |
| Family change (t3 -> m5, x86 -> ARM) | Different price per size; ARM families are often cheaper for the same size. |
| `multi_az = true` (RDS) | Standby instance: roughly double the instance cost. |
| Storage size, IOPS, throughput | Billed per GB-month and per provisioned IOPS/throughput; io1/io2 IOPS are expensive, gp3 includes a baseline. |
| Node group / ASG desired, min size | Linear: 3 -> 10 nodes is about 3.3x compute. |
| Managed clusters (EKS, GKE, AKS control plane, OpenSearch, MSK, Redshift) | Fixed hourly charge per cluster, before any workload. |
| Log retention 0 (never expire) | Storage grows forever; set 30-400 days by need. |
| Many new resources of one type | Check count/for_each: a wrong map can create hundreds. |

## Getting numbers

- Infracost: `infracost breakdown --path plan.json` (separate tool; uses its pricing API
  and needs an API key; ask the user before installing or running it).
- Cloud calculators: AWS Pricing Calculator, Azure Pricing Calculator, Google Cloud Pricing Calculator.
- Tags: make sure cost-allocation tags (`Team`, `Service`, `Environment`) are on every
  resource (`default_tags` in the AWS provider) so the bill can be attributed later.
