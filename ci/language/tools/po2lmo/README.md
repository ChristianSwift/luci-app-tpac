# LuCI po2lmo

The build uses the OpenWrt [LuCI 24.10 compiler sources](https://github.com/openwrt/luci/tree/adaf73f76f0abac4e79b9900bd4c169d6a72cf62/modules/luci-base/src).
The compiler and header are unchanged. Only the standalone hash routine from
`lib/lmo.c` is needed at build time. It is extracted into `lib/hash.c` so building
the catalogue does not require the runtime plural expression parser.

These files retain their upstream copyright notices and Apache-2.0 license.
The compiler is a host tool and is never packaged in the IPK.
