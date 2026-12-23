# Liu Changjie’s Linux kernel patches

[All revisions and evidence](CONTRIBUTIONS.md) · [Maintenance](docs/maintenance.md) · [Machine-readable index](data/archive.json)

<!-- archive:start -->

58 public submission emails · 49 patches · 9 covers · 14 revisions including resends · 7 distinct mainline author commits

## Latest revisions

| Series | Revision | Date | Subsystem | Mainline | Status | Lore | Maintainer | Mainline commit | First release | Files |
|---|---|---|---|---|---|---|---|---|---|---|
| ARM: dts: rockchip: Add Tronlong TL3506-MiniEVM support | v1 | 2026-12-22 | other | 0/3 | Submitted | [thread](https://lore.kernel.org/all/20261222-b4-tl3506-minievm-v1-0-c48bdb63d136@gmail.com/) | – | – | – | [files](patches/other/690a73454b6c34d5e381047cd4df7d57efbef25a94019f188add2b04a4797596/v1/) |
| riscv: dts: spacemit: k1: fix the GPIO register range | v1 | 2026-12-19 | riscv | 0/1 | Submitted | [thread](https://lore.kernel.org/all/20261219-fix-k1-gpio-reg-9addt5p1-v1-1-26595e1fa49a@gmail.com/) | – | – | – | [files](patches/riscv/k1-gpio/v1/) |
| Add support for the SpacemiT K1 CAN0 controller | v2 | 2026-12-02 | can | 4/4 | Mainlined | [thread](https://lore.kernel.org/all/CH5PR19MB997156F41FAD95AC9CE2D38588AC4C2@CH5PR19MB997156.namprd19.prod.outlook.com/) | [mkl/linux-can-next/flexcan-spacemit 8a756008e273](https://git.kernel.org/pub/scm/linux/kernel/git/mkl/linux-can-next.git/commit/?id=8a756008e2734f89d62ce871eac3042d386d7b10)<br>[mkl/linux-can-next/flexcan-spacemit 14f6cde94614](https://git.kernel.org/pub/scm/linux/kernel/git/mkl/linux-can-next.git/commit/?id=14f6cde94614ce1876b1d2eb5abd3e6163e4b6a0)<br>[mkl/linux-can-next/flexcan-spacemit e930a4ff9a9b](https://git.kernel.org/pub/scm/linux/kernel/git/mkl/linux-can-next.git/commit/?id=e930a4ff9a9b4aced2632721e2320e04c384c4d0)<br>[mkl/linux-can-next/flexcan-spacemit 4c9cf37f52b3](https://git.kernel.org/pub/scm/linux/kernel/git/mkl/linux-can-next.git/commit/?id=4c9cf37f52b316ab2d828a77686839921040c819) | [torvalds/linux/master 1733520cdb29](https://github.com/torvalds/linux/commit/1733520cdb291b85d96acf4be4755ba6af94cfa5)<br>[torvalds/linux/master 06ab0f65947e](https://github.com/torvalds/linux/commit/06ab0f65947e162f62963d3572306979f06747d2)<br>[torvalds/linux/master cffe95050620](https://github.com/torvalds/linux/commit/cffe95050620ae21dcbf505baacb2da9346fd912)<br>[torvalds/linux/master 49635d2564cc](https://github.com/torvalds/linux/commit/49635d2564cc4778715e5ad0284d0239ab4b55ee) | – | [files](patches/can/k1-flexcan/v2/) |
| riscv: dts: spacemit: k1: describe the CAN0 controller | v1 | 2026-11-29 | riscv | 0/1 | Submitted | [thread](https://lore.kernel.org/all/CH5PR19MB9971565990F421482921CF595DAC4F2@CH5PR19MB997156.namprd19.prod.outlook.com/) | – | – | – | [files](patches/riscv/k1-can0-dts/v1/) |
| can: peak\_usb: accept short uCAN end-of-list records | v1 | 2026-10-19 | can | 1/1 | Released | [thread](https://lore.kernel.org/all/CH5PR19MB997156AB3BE253C3BE445223B0AC992@CH5PR19MB997156.namprd19.prod.outlook.com/) | – | [torvalds/linux/master 2d4c272e816a](https://github.com/torvalds/linux/commit/2d4c272e816a5b784f1fc7899256f8826df34edb) | v7.4 | [files](patches/can/peak-usb-short-ucan/v1/) |
| ARM: stm32: add STM32H7R7 and ART-Pi2 support | v2 | 2026-07-31 | arm | 0/9 | Submitted | [thread](https://lore.kernel.org/all/MN0PR19MB6091DB524E7A07E16D108F52ACDF2@MN0PR19MB6091.namprd19.prod.outlook.com/) | – | – | – | [files](patches/arm/stm32h7r7-art-pi2/v2/) |
| net: phy: Add Maxio MAE0621A support | v2 | 2026-07-17 | net | 0/2 | Submitted | [thread](https://lore.kernel.org/all/MN0PR19MB609154F210DF84DCB29D3696ACC62@MN0PR19MB6091.namprd19.prod.outlook.com/) | – | – | – | [files](patches/net/maxio-mae0621a/v2/) |
| arm64: dts: rockchip: Add LCKFB Taishan Pi 3M | v2 | 2026-07-14 | rockchip | 2/2 | Released | [thread](https://lore.kernel.org/all/MN0PR19MB60918292CC2D566716815F26ACF92@MN0PR19MB6091.namprd19.prod.outlook.com/) | – | [torvalds/linux/master 0c9d80d2471a](https://github.com/torvalds/linux/commit/0c9d80d2471aa4be144a66b32d87a85ff57b3390)<br>[torvalds/linux/master c748c71d3b2c](https://github.com/torvalds/linux/commit/c748c71d3b2c75e275f24b9fb163ae4994a7cccd) | v7.3 | [files](patches/rockchip/taishan-pi-3m/v2/) |
| phy: rockchip: naneng-combphy: Set RK3576 USB3 SSC downward | v1 | 2026-07-14 | phy | 0/1 | Submitted | [thread](https://lore.kernel.org/all/MN0PR19MB609171877109E10553B5DB5EACF92@MN0PR19MB6091.namprd19.prod.outlook.com/) | – | – | – | [files](patches/phy/rk3576-usb3-ssc/v1/) |

## Tested-by contributions

- [phy: rockchip: naneng-combphy: Always configure SSC spread direction](https://github.com/torvalds/linux/commit/be2b5b17b7053fee142939076746d26b2d6c9702) · v7.2

<!-- archive:end -->
