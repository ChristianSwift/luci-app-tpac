#
# Copyright (C) 2026 OpenWrt TPAC packaging
# Derived from janlay/tpac (GPL-3.0)
#
include $(TOPDIR)/rules.mk

PKG_VERSION:=0.4.0~alpha1
PKG_RELEASE:=22

LUCI_TITLE:=LuCI support for TPAC (TP-LINK AP controller)
LUCI_DEPENDS:=+luci-base +tpac +rpcd +curl
LUCI_PKGARCH:=all

PKG_LICENSE:=GPL-3.0-only
PKG_MAINTAINER:=OpenWrt TPAC contributors

include $(TOPDIR)/feeds/luci/luci.mk

# call BuildPackage - OpenWrt buildroot signature
