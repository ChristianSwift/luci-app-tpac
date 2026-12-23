#
# Copyright (C) 2026 OpenWrt TPAC packaging
# Derived from janlay/tpac (GPL-3.0)
#
include $(TOPDIR)/rules.mk

PKG_VERSION:=0.3.4
PKG_RELEASE:=5

LUCI_TITLE:=TPAC charts for the Vantage dashboard
LUCI_DEPENDS:=+luci-app-tpac
PKG_CONFLICTS:=luci-app-tpac-dashboard
PKG_REPLACES:=luci-app-tpac-dashboard
LUCI_PKGARCH:=all

PKG_LICENSE:=GPL-3.0-only
PKG_MAINTAINER:=OpenWrt TPAC contributors

include $(TOPDIR)/feeds/luci/luci.mk

# call BuildPackage - OpenWrt buildroot signature
