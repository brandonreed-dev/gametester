using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using GameTester.Telemetry;

namespace GameTester.Telemetry.Validation
{
    /// <summary>
    /// Compiles the Unity-free core with LangVersion 9 (Unity's C# level) and asserts its behaviour.
    /// Run with: dotnet run --project engines/unity/validation
    /// </summary>
    internal static class Program
    {
        private static int _failures;

        private static int Main(string[] args)
        {
            if (args.Length >= 2 && args[0] == "--emit")
            {
                Samples.EmitAll(args[1]);
                return 0;
            }

            Run("json: scalar object", TestScalarObject);
            Run("json: nested arrays and objects", TestNested);
            Run("json: string escaping", TestEscaping);
            Run("json: numbers", TestNumbers);
            Run("json: overflow is reported", TestOverflow);

            Run("protocol: hello", TestHello);
            Run("protocol: capabilities", TestCapabilities);
            Run("protocol: state", TestState);
            Run("protocol: perf", TestPerf);
            Run("protocol: mark and assert", TestMarkAssert);
            Run("protocol: input echo", TestInputEcho);

            Run("ring: publishes and drops", TestRing);
            Run("stats: percentiles", TestFrameStats);

            Run("transport: udp", TestUdp);
            Run("transport: tcp", TestTcp);

            Console.WriteLine();
            if (_failures == 0)
            {
                Console.WriteLine("ALL PASS");
                return 0;
            }

            Console.WriteLine(_failures + " FAILURE(S)");
            return 1;
        }

        // -- harness ---------------------------------------------------------------------

        private static void Run(string name, Action test)
        {
            try
            {
                test();
                Console.WriteLine("PASS  " + name);
            }
            catch (Exception ex)
            {
                _failures++;
                Console.WriteLine("FAIL  " + name + " -> " + ex.Message);
            }
        }

        private static string Text(JsonWriter writer)
        {
            return Encoding.UTF8.GetString(writer.Buffer, 0, writer.Length);
        }

        private static void Equal(string expected, string actual)
        {
            if (!string.Equals(expected, actual, StringComparison.Ordinal))
            {
                throw new Exception("expected <" + expected + "> got <" + actual + ">");
            }
        }

        private static void True(bool condition, string message)
        {
            if (!condition)
            {
                throw new Exception(message);
            }
        }

        private static void Close(double expected, double actual, double tolerance, string message)
        {
            if (Math.Abs(expected - actual) > tolerance)
            {
                throw new Exception(message + ": expected " + expected + " got " + actual);
            }
        }

        // -- json ------------------------------------------------------------------------

        private static void TestScalarObject()
        {
            JsonWriter writer = new JsonWriter(256);
            writer.StartObject();
            writer.Property("a");
            writer.Number(1);
            writer.Property("b");
            writer.String("x");
            writer.Property("c");
            writer.Bool(true);
            writer.Property("d");
            writer.Null();
            writer.EndObject();

            Equal("{\"a\":1,\"b\":\"x\",\"c\":true,\"d\":null}", Text(writer));
        }

        private static void TestNested()
        {
            JsonWriter writer = new JsonWriter(256);
            writer.StartObject();
            writer.Property("pos");
            writer.StartArray();
            writer.Number(1.5, 1);
            writer.Number(-2.0, 1);
            writer.EndArray();
            writer.Property("items");
            writer.StartArray();
            writer.StartObject();
            writer.Property("id");
            writer.Number(7);
            writer.EndObject();
            writer.StartObject();
            writer.Property("id");
            writer.Number(8);
            writer.EndObject();
            writer.EndArray();
            writer.EndObject();

            Equal("{\"pos\":[1.5,-2.0],\"items\":[{\"id\":7},{\"id\":8}]}", Text(writer));
        }

        private static void TestEscaping()
        {
            JsonWriter writer = new JsonWriter(256);
            writer.StartObject();
            writer.Property("s");
            writer.String("a\"b\\c\n\u00e9");
            writer.EndObject();

            Equal("{\"s\":\"a\\\"b\\\\c\\n\\u00e9\"}", Text(writer));
        }

        private static void TestNumbers()
        {
            JsonWriter writer = new JsonWriter(256);
            writer.StartArray();
            writer.Number(0L);
            writer.Number(-5L);
            writer.Number(long.MaxValue);
            writer.Number(12.3456, 2);
            writer.Number(-0.5, 1);
            writer.EndArray();

            Equal("[0,-5,9223372036854775807,12.35,-0.5]", Text(writer));
        }

        private static void TestOverflow()
        {
            JsonWriter writer = new JsonWriter(64);
            writer.StartObject();
            writer.Property("padding");
            writer.String(new string('x', 200));
            writer.EndObject();

            True(writer.Overflowed, "overflow should be reported");
        }

        // -- protocol --------------------------------------------------------------------

        private static void TestHello()
        {
            JsonWriter writer = new JsonWriter(1024);
            HelloInfo hello = new HelloInfo();
            hello.EngineVersion = "6000.3.1f1";
            hello.BuildId = "abc123";
            hello.GameVersion = "0.9.4";
            hello.Variant = "B";
            hello.Seed = 8812;
            hello.UptimeMs = 912340;
            hello.UtcMs = 1763500000000;
            hello.Abi = "64-bit";
            hello.ApiLevel = 36;
            hello.Device = "Pixel 8";

            Protocol.WriteHello(writer, hello);
            JsonElement root = JsonDocument.Parse(Text(writer)).RootElement;

            Equal("hello", root.GetProperty("type").GetString());
            True(root.GetProperty("protocol").GetInt32() == 1, "protocol");
            Equal("unity", root.GetProperty("engine").GetString());
            Equal("B", root.GetProperty("variant").GetString());
            True(root.GetProperty("seed").GetInt32() == 8812, "seed");
            True(root.GetProperty("clock").GetProperty("uptime_ms").GetInt64() == 912340, "uptime");
            True(root.GetProperty("target").GetProperty("api").GetInt32() == 36, "api");
            JsonElement ignored;
            True(!root.TryGetProperty("t_mono_ms", out ignored), "hello must not carry t_mono_ms");
        }

        private static void TestCapabilities()
        {
            JsonWriter writer = new JsonWriter(1024);
            Capabilities caps = new Capabilities();
            caps.EntityVelocity = false;
            caps.StateHz = 30;
            caps.MaxEntities = 64;
            caps.DisplayWidth = 1080;
            caps.DisplayHeight = 2400;

            Protocol.WriteCapabilities(writer, caps);
            JsonElement root = JsonDocument.Parse(Text(writer)).RootElement;

            Equal("capabilities", root.GetProperty("type").GetString());
            True(root.GetProperty("entities").GetBoolean(), "entities");
            True(!root.GetProperty("entity_velocity").GetBoolean(), "entity_velocity");
            True(root.GetProperty("max_entities").GetInt32() == 64, "max_entities");
            True(root.GetProperty("state_hz").GetInt32() == 30, "state_hz");
            True(root.GetProperty("display").GetProperty("width").GetInt32() == 1080, "display.width");
            True(root.GetProperty("display").GetProperty("height").GetInt32() == 2400, "display.height");
        }

        private static void TestState()
        {
            JsonWriter writer = new JsonWriter(8192);
            StateSnapshot snapshot = new StateSnapshot();
            snapshot.Scene = "level_01";
            snapshot.State = "combat";
            snapshot.Screen = "hud";
            snapshot.Player = new PlayerState
            {
                X = 1240,
                Y = 880,
                VX = 0,
                VY = 0,
                HasVelocity = true,
                Hp = 74,
                Gold = 320,
                HasGold = true
            };
            snapshot.Entities.Add(new EntityState
            {
                Id = 91,
                Type = "projectile",
                X = 900,
                Y = 410,
                VX = -12.4f,
                VY = 3.1f,
                HasVelocity = true,
                HitRadius = 22,
                TtlMs = 480,
                HasTtl = true
            });
            snapshot.Affordances.Add(new UiAffordance
            {
                Id = "btn_pause",
                Label = "Pause",
                X = 1180,
                Y = 12,
                Width = 100,
                Height = 100,
                Enabled = true
            });

            Protocol.WriteState(writer, snapshot, 912371);
            JsonElement root = JsonDocument.Parse(Text(writer)).RootElement;

            Equal("state", root.GetProperty("type").GetString());
            True(root.GetProperty("t_mono_ms").GetInt64() == 912371, "t_mono_ms");
            Equal("level_01", root.GetProperty("scene").GetString());
            Close(1240, root.GetProperty("player").GetProperty("pos")[0].GetDouble(), 0.001, "player.x");
            True(root.GetProperty("player").GetProperty("res").GetProperty("gold").GetInt32() == 320, "gold");

            JsonElement entity = root.GetProperty("entities")[0];
            True(entity.GetProperty("id").GetInt32() == 91, "entity id");
            Close(-12.4, entity.GetProperty("vel")[0].GetDouble(), 0.001, "entity vx");
            Close(22, entity.GetProperty("r_hit").GetDouble(), 0.001, "r_hit");
            True(entity.GetProperty("ttl_ms").GetInt32() == 480, "ttl");

            JsonElement affordance = root.GetProperty("ui").GetProperty("affordances")[0];
            Equal("btn_pause", affordance.GetProperty("id").GetString());
            True(affordance.GetProperty("enabled").GetBoolean(), "enabled");
            True(affordance.GetProperty("bounds").GetArrayLength() == 4, "bounds length");
        }

        private static void TestPerf()
        {
            JsonWriter writer = new JsonWriter(1024);
            PerfSample perf = new PerfSample();
            perf.FrameMs = 16.8f;
            perf.Fps = 59.5f;
            perf.CpuMs = 9.1f;
            perf.GpuMs = 11.2f;
            perf.DrawCalls = 143;
            perf.Tris = 210000;
            perf.MemMb = 812f;

            Protocol.WritePerf(writer, perf, 912900);
            JsonElement root = JsonDocument.Parse(Text(writer)).RootElement;

            Equal("perf", root.GetProperty("type").GetString());
            Close(16.8, root.GetProperty("frame_ms").GetDouble(), 0.01, "frame_ms");
            Close(59.5, root.GetProperty("fps").GetDouble(), 0.01, "fps");
            True(root.GetProperty("draw_calls").GetInt32() == 143, "draw_calls");
            True(root.GetProperty("tris").GetInt32() == 210000, "tris");
        }

        private static void TestMarkAssert()
        {
            JsonWriter writer = new JsonWriter(1024);
            Protocol.WriteMark(writer, "boss_phase_2", "shield dropped", 912900);
            JsonElement mark = JsonDocument.Parse(Text(writer)).RootElement;
            Equal("mark", mark.GetProperty("type").GetString());
            Equal("boss_phase_2", mark.GetProperty("label").GetString());
            Equal("shield dropped", mark.GetProperty("note").GetString());

            writer.Reset();
            Protocol.WriteAssert(writer, "gold_never_negative", false, "gold = -12 after purchase", "high", 913500);
            JsonElement assertion = JsonDocument.Parse(Text(writer)).RootElement;
            Equal("assert", assertion.GetProperty("type").GetString());
            True(!assertion.GetProperty("ok").GetBoolean(), "ok");
            Equal("high", assertion.GetProperty("severity").GetString());
        }

        private static void TestInputEcho()
        {
            JsonWriter writer = new JsonWriter(512);
            TouchEcho echo = new TouchEcho();
            echo.Pointer = 2;
            echo.X = 1204.4f;
            echo.Y = 812.6f;
            echo.EventTimeMs = 912368;

            Protocol.WriteInputEcho(writer, "DOWN", echo);
            JsonElement root = JsonDocument.Parse(Text(writer)).RootElement;

            Equal("input_echo", root.GetProperty("type").GetString());
            Equal("touch", root.GetProperty("ev").GetString());
            Equal("DOWN", root.GetProperty("action").GetString());
            True(root.GetProperty("event_time_ms").GetInt64() == 912368, "event_time_ms");
            True(root.GetProperty("pointer").GetInt32() == 2, "pointer");
            Close(1204.4, root.GetProperty("x").GetDouble(), 0.01, "x");
        }

        // -- ring and stats --------------------------------------------------------------

        private static void TestRing()
        {
            MessageRing ring = new MessageRing(2, 256);
            JsonWriter writer = new JsonWriter(128);

            for (int n = 1; n <= 3; n++)
            {
                writer.Reset();
                writer.StartObject();
                writer.Property("n");
                writer.Number(n);
                writer.EndObject();

                bool published = ring.TryPublish(writer);
                if (n <= 2)
                {
                    True(published, "publish " + n + " should succeed");
                }
                else
                {
                    True(!published, "third publish should be dropped");
                }
            }

            True(ring.Dropped == 1, "dropped count");
            True(ring.Pending == 2, "pending count");

            byte[] buffer;
            True(ring.TryTake(out buffer), "take first");
            Equal("{\"n\":1}", Encoding.UTF8.GetString(buffer, MessageRing.HeaderBytes, MessageRing.ReadLength(buffer)));
            ring.Return(buffer);

            True(ring.TryTake(out buffer), "take second");
            Equal("{\"n\":2}", Encoding.UTF8.GetString(buffer, MessageRing.HeaderBytes, MessageRing.ReadLength(buffer)));
            ring.Return(buffer);

            True(!ring.TryTake(out buffer), "ring should be empty");
        }

        private static void TestFrameStats()
        {
            FrameStats stats = new FrameStats(100);
            for (int i = 1; i <= 100; i++)
            {
                stats.Add(i);
            }

            Close(50.5, stats.Mean(), 0.01, "mean");
            Close(50.5, stats.Percentile(50f), 0.6, "p50");
            Close(95.05, stats.Percentile(95f), 0.6, "p95");
            Close(1000.0 / 50.5, stats.Fps(), 0.01, "fps");
        }

        // -- transports ------------------------------------------------------------------

        private static void TestUdp()
        {
            using (UdpClient receiver = new UdpClient(new IPEndPoint(IPAddress.Loopback, 0)))
            {
                int port = ((IPEndPoint)receiver.Client.LocalEndPoint).Port;

                using (UdpSender sender = new UdpSender("127.0.0.1", port))
                {
                    byte[] payload = Encoding.UTF8.GetBytes("{\"ok\":true}");
                    sender.Send(payload, 0, payload.Length);

                    Task<UdpReceiveResult> receive = receiver.ReceiveAsync();
                    True(receive.Wait(2000), "udp receive timed out");
                    Equal("{\"ok\":true}", Encoding.UTF8.GetString(receive.Result.Buffer));
                }
            }
        }

        private static void TestTcp()
        {
            TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();

            try
            {
                int port = ((IPEndPoint)listener.LocalEndpoint).Port;
                Task<TcpClient> accept = listener.AcceptTcpClientAsync();

                using (TcpSender sender = new TcpSender("127.0.0.1", port))
                {
                    byte[] payload = Encoding.UTF8.GetBytes("{\"ok\":true}");
                    sender.Send(payload, 0, payload.Length);

                    True(accept.Wait(2000), "tcp accept timed out");

                    using (TcpClient client = accept.Result)
                    using (NetworkStream stream = client.GetStream())
                    {
                        Equal("{\"ok\":true}\n", ReadLine(stream, 2000));
                    }
                }
            }
            finally
            {
                listener.Stop();
            }
        }

        private static string ReadLine(NetworkStream stream, int timeoutMs)
        {
            byte[] buffer = new byte[256];
            int length = 0;
            DateTime deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);

            while (DateTime.UtcNow < deadline && length < buffer.Length)
            {
                if (!stream.DataAvailable)
                {
                    System.Threading.Thread.Sleep(5);
                    continue;
                }

                int read = stream.Read(buffer, length, buffer.Length - length);
                if (read <= 0)
                {
                    break;
                }

                int previous = length;
                length += read;

                for (int i = previous; i < length; i++)
                {
                    if (buffer[i] == (byte)'\n')
                    {
                        return Encoding.UTF8.GetString(buffer, 0, i + 1);
                    }
                }
            }

            return Encoding.UTF8.GetString(buffer, 0, length);
        }


    }
}
