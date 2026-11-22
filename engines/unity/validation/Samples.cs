using System;
using System.IO;
using System.Text;
using GameTester.Telemetry;

namespace GameTester.Telemetry.Validation
{
    /// <summary>Writes one wire-format sample per message type for schema validation.</summary>
    public static class Samples
    {
        public static void EmitAll(string directory)
        {
            Directory.CreateDirectory(directory);
            Write(directory, "hello", WriteHello);
            Write(directory, "capabilities", WriteCapabilities);
            Write(directory, "state", WriteState);
            Write(directory, "perf", WritePerf);
            Write(directory, "event", WriteEvent);
            Write(directory, "mark", WriteMark);
            Write(directory, "input_echo", WriteInputEcho);
            Write(directory, "assert", WriteAssert);
            Write(directory, "bye", WriteBye);
        }

        private static void Write(string directory, string name, Action<JsonWriter> write)
        {
            JsonWriter writer = new JsonWriter(16384);
            write(writer);
            string path = Path.Combine(directory, name + ".json");
            byte[] payload = new byte[writer.Length];
            Buffer.BlockCopy(writer.Buffer, 0, payload, 0, writer.Length);
            File.WriteAllBytes(path, payload);
            Console.WriteLine("wrote " + path + " (" + writer.Length + " bytes)");
        }

        private static JsonWriter New()
        {
            return new JsonWriter(16384);
        }

        private static void WriteHello(JsonWriter writer)
        {
            HelloInfo hello = new HelloInfo();
            hello.EngineVersion = "6000.3.1f1";
            hello.BuildId = "0f3c9a1";
            hello.GameVersion = "0.9.4";
            hello.Variant = "B";
            hello.Seed = 8812;
            hello.UptimeMs = 912340;
            hello.UtcMs = 1763500000000;
            hello.Abi = "64-bit";
            hello.ApiLevel = 36;
            hello.Device = "Pixel 8";
            Protocol.WriteHello(writer, hello);
        }

        private static void WriteCapabilities(JsonWriter writer)
        {
            Capabilities caps = new Capabilities();
            caps.StateHz = 30;
            caps.MaxEntities = 64;
            caps.DisplayWidth = 1080;
            caps.DisplayHeight = 2400;
            Protocol.WriteCapabilities(writer, caps);
        }

        private static void WriteState(JsonWriter writer)
        {
            StateSnapshot snapshot = new StateSnapshot();
            snapshot.Scene = "level_01";
            snapshot.State = "combat";
            snapshot.Screen = "hud";
            snapshot.Player = new PlayerState
            {
                X = 1240f,
                Y = 880f,
                HasVelocity = true,
                Hp = 74f,
                Gold = 320,
                HasGold = true
            };
            snapshot.Entities.Add(new EntityState
            {
                Id = 91,
                Type = "projectile",
                X = 900f,
                Y = 410f,
                VX = -12.4f,
                VY = 3.1f,
                HasVelocity = true,
                HitRadius = 22f,
                TtlMs = 480,
                HasTtl = true
            });
            snapshot.Affordances.Add(new UiAffordance
            {
                Id = "btn_pause",
                Label = "Pause",
                X = 1180f,
                Y = 12f,
                Width = 100f,
                Height = 100f,
                Enabled = true
            });
            Protocol.WriteState(writer, snapshot, 912371);
        }

        private static void WritePerf(JsonWriter writer)
        {
            PerfSample perf = new PerfSample();
            perf.FrameMs = 16.8f;
            perf.Fps = 59.5f;
            perf.CpuMs = 9.1f;
            perf.GpuMs = 11.2f;
            perf.DrawCalls = 143;
            perf.Tris = 210000;
            perf.MemMb = 812f;
            Protocol.WritePerf(writer, perf, 912900);
        }

        private static void WriteEvent(JsonWriter writer)
        {
            Protocol.WriteEvent(writer, "level_complete", "level_01", 84210, 913400);
        }

        private static void WriteMark(JsonWriter writer)
        {
            Protocol.WriteMark(writer, "boss_phase_2", "shield dropped", 912900);
        }

        private static void WriteInputEcho(JsonWriter writer)
        {
            TouchEcho echo = new TouchEcho();
            echo.Pointer = 0;
            echo.X = 1204f;
            echo.Y = 812f;
            echo.EventTimeMs = 912368;
            Protocol.WriteInputEcho(writer, "DOWN", echo);
        }

        private static void WriteAssert(JsonWriter writer)
        {
            Protocol.WriteAssert(writer, "gold_never_negative", false, "gold = -12 after purchase", "high", 913500);
        }

        private static void WriteBye(JsonWriter writer)
        {
            Protocol.WriteBye(writer, 914000);
        }
    }
}
