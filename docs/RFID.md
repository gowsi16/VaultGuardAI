# CF81x RFID integration

The supplied `RFID.zip` contains `MainForm.cs`, `SettingsForm.cs`, `LockerConfig.cs`,
`ChannelRegion.cs`, `CustomControl.dll`, `UHFEvenReader.dll`, `hidapi.dll`, and
`build.cmd`. The PE machine value of all three SDK DLLs is `0x14c` (x86).
The WinForms build targets x86 .NET Framework 4. The sample opens
`UHF_RFID_Net.Reader` with `Open(host, port, 3000, true)`, configures `Devicepara`
for TID (`Area=2`), and reads `TagItem` via `ISO.GetTagUii(500)`.
The observed managed API calls are `Reader.Close()`, `Reader.GetDevicePara()`,
`Reader.SetDevicePara(Devicepara)`, `Reader.GetAntPower()`,
`Reader.SetAntPower(AntPower)`, `Reader.ISO.Inventory(0, 0)`, and
`Reader.ISO.InventoryStop(timeoutMs)`. `TagItem.Code` is a byte array;
`TagItem.Antenna` and `TagItem.Rssi` are used directly. The sample checks
`ReaderException.ERROR_CMD_COMM_TIMEOUT` and `ERROR_CMD_NO_TAG` as normal
inventory timeouts. `CustomControl.dll` depends on the colocated vendor
`UHFEvenReader.dll`, `hidapi.dll`, and `log4net.dll` package used by `build.cmd`.
The SDK sample supports eight antenna bits. It does not establish a simultaneous
EPC and TID read path. The bridge reports TID and leaves EPC empty.

## Install on Windows

1. Review vendor redistribution rights before packaging the DLLs. Copy
   `CustomControl.dll`, `UHFEvenReader.dll`, `hidapi.dll`, and `log4net.dll`
   from the supplied archive into `rfid_bridge/vendor/`. This directory is
   ignored by Git. Do not commit the archive, logs, tag identifiers or secrets.
2. Run `rfid_bridge\build.cmd` from the repository root. This uses the x86
   .NET Framework compiler at `%WINDIR%\Microsoft.NET\Framework\v4.0.30319`.
3. Start the existing application with `python main.py`.
4. In **Configuration → RFID Setup**, create or select a reader. Set connection
   type to `cf81x`, enter the device IP and TCP port, save, then Connect and
   Start Inventory. `192.168.1.200:2022` is only an editable example.
5. In Antenna Configuration, set enabled ports 1–8 and enter existing zone IDs
   such as `vault-entrance` and `vault-room`. Save before starting inventory.

Reader power changes only when the operator clicks **Apply saved power to reader**
after saving and stopping inventory. The bridge verifies all eight values by
readback; some firmware may reject per-port power. Regulatory frequency is not
changed by the bridge. The SDK
reports TID and RSSI from the configured port; it does not prove physical
presence, movement, or person identity. Ubuntu needs a vendor Linux SDK or
documented protocol. No physical reader was available for validation.
