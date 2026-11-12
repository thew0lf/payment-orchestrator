# Reads the control matrix and returns one tag map per control, so a resource declares the controls
# it implements with `tags = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_integrity)`.
#
# AWS tag values cannot hold parentheses or commas, so "164.312(a)(2)(iv)" becomes
# "164.312.a.2.iv" and lists are space separated. GCP labels are stricter still (lowercase, 63
# characters, no spaces), so the GCP output carries only the control id; the matrix holds the rest.

variable "matrix_path" {
  type        = string
  description = "Path to controls/matrix.yaml."
}

locals {
  matrix = yamldecode(file(var.matrix_path)).controls

  clean = { for id, c in local.matrix : id => {
    pci   = join(" ", [for r in c.pci : replace(replace(r, "(", "."), ")", "")])
    soc2  = join(" ", c.soc2)
    iso   = join(" ", c.iso27001)
    hipaa = join(" ", [for r in c.hipaa : replace(replace(r, "(", "."), ")", "")])
  } }
}

output "aws_tags" {
  description = "Map of control id to a one-entry tag map: { \"ctrl:<id>\" = \"pci ... / soc2 ... / iso ... / hipaa ...\" }."
  value = { for id, c in local.clean : id => {
    "ctrl:${id}" = substr(trimspace(join(" / ", compact([
      c.pci == "" ? "" : "pci ${c.pci}",
      c.soc2 == "" ? "" : "soc2 ${c.soc2}",
      c.iso == "" ? "" : "iso ${c.iso}",
      c.hipaa == "" ? "" : "hipaa ${c.hipaa}",
    ]))), 0, 256)
  } }
}

output "gcp_labels" {
  description = "Map of control id to a one-entry label map: { \"ctrl-<id>\" = \"on\" }."
  value       = { for id, _ in local.matrix : id => { substr("ctrl-${replace(id, "_", "-")}", 0, 63) = "on" } }
}

output "ids" {
  value = keys(local.matrix)
}
