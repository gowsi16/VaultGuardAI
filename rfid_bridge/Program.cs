using System;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Threading;
using UHF_RFID_Net;

// CF81x SDK host: one x86 process per physical reader. stdout is JSON only.
internal static class Program {
    static readonly Reader Reader = new Reader();
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly object Gate = new object();
    static Thread inventory;
    static volatile bool running;
    static int mask = 1;
    static void Send(object value) { lock (Gate) Console.WriteLine(Json.Serialize(value)); }
    static void Stop() {
        running = false;
        if (inventory != null && inventory.IsAlive) inventory.Join(2000);
        inventory = null;
        if (Reader.IsOpened) { try { Reader.ISO.InventoryStop(1000); } catch (ReaderException) {} }
    }
    static void Scan() {
        try {
            Devicepara p = Reader.GetDevicePara();
            p.Ant = (byte)mask;
            p.Area = 2; // SDK sample: TID. EPC is unavailable in this mode.
            p.Startaddr = 0; p.DataLen = 12; p.Protocol = 0;
            Reader.SetDevicePara(p);
            p = Reader.GetDevicePara();
            bool commandMode = p.Workmode == 0;
            if (commandMode) Reader.ISO.Inventory(0, 0);
            Send(new {type="inventory", state="running"});
            while (running && Reader.IsOpened) {
                try {
                    TagItem tag = Reader.ISO.GetTagUii(500);
                    if (tag != null && tag.Code != null && tag.Code.Length > 0)
                        Send(new {type="tag", tid=BitConverter.ToString(tag.Code).Replace("-", ""), antenna=tag.Antenna, rssi=tag.Rssi});
                } catch (ReaderException ex) {
                    if (ex.ErrorCode != ReaderException.ERROR_CMD_COMM_TIMEOUT && ex.ErrorCode != ReaderException.ERROR_CMD_NO_TAG) throw;
                }
            }
            if (commandMode && Reader.IsOpened) Reader.ISO.InventoryStop(1000);
        } catch (Exception ex) { Console.Error.WriteLine(ex); Send(new {type="error", message=ex.Message}); }
        finally { running=false; Send(new {type="inventory", state="stopped"}); }
    }
    static void Main() {
        string line;
        while ((line=Console.ReadLine()) != null) {
            try {
                var cmd=Json.Deserialize<Dictionary<string,object>>(line);
                string action=Convert.ToString(cmd["command"]);
                if (action=="connect") {
                    Stop(); if (Reader.IsOpened) Reader.Close();
                    Reader.Open(Convert.ToString(cmd["host"]), Convert.ToUInt16(cmd["port"]), 3000, true);
                    Devicepara p=Reader.GetDevicePara();
                    Send(new {type="status", connected=Reader.IsOpened, antenna_mask=p.Ant, power=p.Power, workmode=p.Workmode});
                } else if (action=="start") {
                    if (!Reader.IsOpened) throw new InvalidOperationException("Reader disconnected");
                    if (!running) { mask=Convert.ToInt32(cmd["antenna_mask"]); if (mask<1 || mask>255) throw new ArgumentException("Invalid antenna mask"); running=true; inventory=new Thread(Scan); inventory.IsBackground=true; inventory.Start(); }
                } else if (action=="stop") { Stop(); }
                else if (action=="set_power") {
                    if (!Reader.IsOpened || running) throw new InvalidOperationException("Stop inventory before changing power");
                    var values=(System.Collections.IList)cmd["powers"];
                    if (values.Count != 8) throw new ArgumentException("Eight power values required");
                    byte[] power=new byte[8];
                    for (int i=0;i<8;i++) { int v=Convert.ToInt32(values[i]); if (v<0 || v>33) throw new ArgumentException("Power out of range"); power[i]=(byte)v; }
                    Reader.SetAntPower(new AntPower { EN=1, ANT=power });
                    AntPower actual=Reader.GetAntPower();
                    if (actual.EN!=1 || actual.ANT==null || actual.ANT.Length!=8)
                        throw new InvalidOperationException("Per-port power unsupported by this reader");
                    for (int i=0;i<8;i++) if (actual.ANT[i]!=power[i])
                        throw new InvalidOperationException("Antenna power readback differs from requested value");
                    Send(new {type="status", connected=true, power_verified=true, antenna_power=actual.ANT});
                }
                else if (action=="status") Send(new {type="status", connected=Reader.IsOpened, inventory=running});
                else if (action=="disconnect") { Stop(); if (Reader.IsOpened) Reader.Close(); Send(new {type="status", connected=false}); }
                else if (action=="shutdown") break;
                else throw new ArgumentException("Unknown command");
            } catch (Exception ex) { Console.Error.WriteLine(ex); Send(new {type="error", message=ex.Message}); }
        }
        Stop(); if (Reader.IsOpened) Reader.Close();
    }
}
