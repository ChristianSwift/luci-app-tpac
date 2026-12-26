#
# Copyright (C) 2026 OpenWrt TPAC packaging
# Derived from janlay/tpac (GPL-3.0)
#
include $(TOPDIR)/rules.mk

PKG_NAME:=tpac
PKG_VERSION:=0.4.0~alpha1
PKG_RELEASE:=22

PKG_MAINTAINER:=OpenWrt TPAC contributors
PKG_LICENSE:=GPL-3.0-only
PKG_LICENSE_FILES:=../LICENSE

include $(INCLUDE_DIR)/package.mk

define Package/tpac
  SECTION:=net
  CATEGORY:=Network
  TITLE:=TP-LINK AP software controller (tpacd)
  URL:=https://github.com/janlay/tpac
  DEPENDS:=+python3 +python3-cryptography +dnsmasq
endef

define Package/tpac/description
  OpenWrt daemon that speaks CAPWAP/DTLS to TP-LINK EAP/AP devices,
  exposing a local ISAPI V1 JSON API. Protocol core derived from janlay/tpac.
endef

define Package/tpac/conffiles
/etc/config/tpac
/etc/tpac/
endef

define Build/Compile
endef

define Package/tpac/install
	$(INSTALL_DIR) $(1)/etc/init.d
	$(INSTALL_BIN) ./files/etc/init.d/tpac $(1)/etc/init.d/tpac
	$(INSTALL_DIR) $(1)/etc/config
	$(INSTALL_CONF) ./files/etc/config/tpac $(1)/etc/config/tpac
	$(INSTALL_DIR) $(1)/usr/sbin
	$(INSTALL_BIN) ./files/usr/sbin/tpacd $(1)/usr/sbin/tpacd
	$(INSTALL_DIR) $(1)/usr/libexec
	$(INSTALL_BIN) ./files/usr/libexec/tpac-dhcp-sync $(1)/usr/libexec/tpac-dhcp-sync
	$(INSTALL_DIR) $(1)/usr/lib/tpac
	$(CP) ./files/usr/lib/tpac/* $(1)/usr/lib/tpac/
endef

$(eval $(call BuildPackage,tpac))
