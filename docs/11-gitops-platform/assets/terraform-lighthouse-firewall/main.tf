terraform {
  required_version = ">= 1.6"

  required_providers {
    tencentcloud = {
      source  = "tencentcloudstack/tencentcloud"
      version = ">= 1.81, < 2.0"
    }
  }
}

provider "tencentcloud" {
  region = var.region

  # 凭据通过环境变量注入，禁止写死在代码里：
  #   TENCENTCLOUD_SECRET_ID
  #   TENCENTCLOUD_SECRET_KEY
}

locals {
  # 本次要新增放行的中继端口（12 条）
  relay_rules = [
    { protocol = "TCP", port = "8443", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "derper https/derp" },
    { protocol = "UDP", port = "3478", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "derper stun" },
    { protocol = "TCP", port = "8080", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "derper http" },

    { protocol = "TCP", port = "21115", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "rustdesk nat test" },
    { protocol = "TCP", port = "21116", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "rustdesk hbbs" },
    { protocol = "UDP", port = "21116", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "rustdesk hbbs" },
    { protocol = "TCP", port = "21117", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "rustdesk hbbr relay" },
    { protocol = "TCP", port = "21118", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "rustdesk websocket" },
    { protocol = "TCP", port = "21119", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "rustdesk websocket relay" },

    { protocol = "TCP", port = "7000", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "frps control" },
    { protocol = "TCP", port = "8089", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "frps http vhost" },
    { protocol = "TCP", port = "8449", cidr_block = var.allowed_cidr, action = "ACCEPT", description = "frps https vhost" },
  ]

  # 现有规则：由 scripts/dump-rules.sh 从 API 导出。
  # 缺失时为 null —— 下方 precondition 会拒绝 apply，防止把原有规则（含 22）清空。
  existing_rules = try(jsondecode(file("${path.module}/existing-rules.json")), null)

  # 当前 provider（1.83.x）的 schema 只有 cidr_block，Read 只读 CidrBlock，
  # 线上 IPv6 规则（Ipv6CidrBlock）读不回来。
  # 只要快照里还有 IPv6，就说明 apply 会删掉它们 —— 必须拒绝。
  has_ipv6 = anytrue([
    for r in coalesce(local.existing_rules, []) : can(regex(":", r.cidr_block))
  ])

  # 只把 IPv4 规则放进配置，避免 provider 在 plan 阶段直接报错；
  # IPv6 规则由上面的 precondition 拦截，而不是“假装不存在”。
  existing_ipv4 = [
    for r in coalesce(local.existing_rules, []) : r
    if !can(regex(":", r.cidr_block))
  ]

  # 合并去重：同一 protocol+port+cidr+action 只保留一条；
  # relay_rules 在后，因此新增规则会覆盖同键的旧描述。
  merged = {
    for r in concat(local.existing_ipv4, local.relay_rules) :
    "${r.protocol}|${r.port}|${r.cidr_block}|${r.action}" => r
  }
  all_rules = values(local.merged)
}

# ⚠️ 该资源独占管理「整个实例的防火墙规则表」：
# 配置里没有的规则，apply 时会被删除。
#
# 本目录默认不会真正执行 apply：线上存在 IPv6 规则时，precondition 会拒绝。
# 当前 provider 不支持 IPv6，等升级到支持 Ipv6CidrBlock 的版本后，
# 把 IPv6 字段补进配置，再走 dump -> import -> plan -> apply。
resource "tencentcloud_lighthouse_firewall_rule" "relay" {
  instance_id = var.instance_id

  dynamic "firewall_rules" {
    for_each = local.all_rules
    content {
      protocol                  = firewall_rules.value.protocol
      port                      = firewall_rules.value.port
      cidr_block                = firewall_rules.value.cidr_block
      action                    = firewall_rules.value.action
      firewall_rule_description = firewall_rules.value.description
    }
  }

  lifecycle {
    # 防止误操作把整张规则表 destroy；确需销毁时先注释掉并走变更审批。
    prevent_destroy = true

    precondition {
      condition     = local.existing_rules != null && length(local.existing_rules) > 0
      error_message = "缺少 existing-rules.json（现有防火墙规则快照）。先运行 scripts/dump-rules.sh <lhins-id>，否则 apply 会清空原有规则并把 SSH 锁死。"
    }

    precondition {
      condition     = !local.has_ipv6
      error_message = "快照里存在 IPv6 规则，但当前 provider 读不到 Ipv6CidrBlock；apply 会删除这些规则。拒绝执行，请升级 provider 或改用追加型 API。"
    }

    precondition {
      condition = anytrue([
        for r in coalesce(local.existing_rules, []) :
        r.port == "ALL" || r.port == "22" || contains(split(",", r.port), "22")
      ])
      error_message = "导出的规则里没有 22 端口（或 ALL），拒绝 apply 以免锁死 SSH。请人工核对 existing-rules.json。"
    }
  }

  # 首次使用必须先 import，让 state 与线上一致：
  #   terraform import tencentcloud_lighthouse_firewall_rule.relay lhins-xxxxxxxx
}
