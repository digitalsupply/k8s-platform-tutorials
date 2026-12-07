variable "region" {
  description = "腾讯云地域。Lighthouse 防火墙是实例级资源，地域需与实例一致"
  type        = string
  default     = "ap-beijing"
}

variable "instance_id" {
  description = "Lighthouse 实例 ID（lhins-xxxx），不是底层 CVM 的 ins-xxxx"
  type        = string

  validation {
    condition     = can(regex("^lhins-[a-z0-9]+$", var.instance_id))
    error_message = "Lighthouse 实例 ID 必须形如 lhins-xxxxxxxx（metadata 里的 ins-xxx 是底层 CVM ID，不能用）"
  }
}

variable "allowed_cidr" {
  description = "新增规则的来源网段；默认 0.0.0.0/0，可收紧为固定 IP 段"
  type        = string
  default     = "0.0.0.0/0"

  validation {
    condition     = can(regex("^([0-9]{1,3}\\.){3}[0-9]{1,3}/[0-9]{1,2}$", var.allowed_cidr))
    error_message = "allowed_cidr 目前只接受 IPv4 CIDR（当前 provider 的 Lighthouse 防火墙不支持 IPv6）。"
  }
}
