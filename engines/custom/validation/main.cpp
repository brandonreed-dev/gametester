#define _CRT_SECURE_NO_WARNINGS

// Validates the custom-engine SDK: StateWriter fidelity, real UDP/TCP loopback, and schema samples.
//
// Build: engines\custom\validation\build.bat
// Emit:  custom_validation.exe --emit ..\..\..\build\custom_samples

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <string>
#include <thread>
#include <vector>

#include "gametester_telemetry.h"

using namespace GameTester;

namespace
{
    int GFailures = 0;

#if defined(_WIN32)
    using SockLen = int;
#else
    using SockLen = socklen_t;
#endif

    void Check(const char* Name, bool bOk, const std::string& Detail = std::string())
    {
        if (bOk)
        {
            std::printf("PASS  %s\n", Name);
        }
        else
        {
            ++GFailures;
            std::printf("FAIL  %s", Name);
            if (!Detail.empty())
            {
                std::printf(" -> %s", Detail.c_str());
            }
            std::printf("\n");
        }
    }

    bool Contains(const std::string& Haystack, const char* Needle)
    {
        return Haystack.find(Needle) != std::string::npos;
    }

    void SleepMs(int Milliseconds)
    {
        std::this_thread::sleep_for(std::chrono::milliseconds(Milliseconds));
    }

    bool WaitReadable(detail::SocketHandle Socket, int TimeoutMs)
    {
        fd_set ReadSet;
        FD_ZERO(&ReadSet);
        FD_SET(Socket, &ReadSet);

        timeval Timeout = {};
        Timeout.tv_sec = TimeoutMs / 1000;
        Timeout.tv_usec = (TimeoutMs % 1000) * 1000;

        const int Ready = select(
            static_cast<int>(Socket) + 1,
            &ReadSet,
            nullptr,
            nullptr,
            &Timeout);

        return Ready > 0;
    }

    void ReadAvailable(detail::SocketHandle Socket, std::string& Out)
    {
        char Buffer[4096];
        while (WaitReadable(Socket, 0))
        {
            const int Received = recv(Socket, Buffer, sizeof(Buffer), 0);
            if (Received <= 0)
            {
                break;
            }

            Out.append(Buffer, Buffer + Received);
        }
    }

    bool BindLoopback(detail::SocketHandle Socket, int& OutPort)
    {
        sockaddr_in Address = {};
        Address.sin_family = AF_INET;
        Address.sin_port = 0;
        Address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

        if (bind(Socket, reinterpret_cast<const sockaddr*>(&Address), sizeof(Address)) != 0)
        {
            return false;
        }

        sockaddr_in Bound = {};
        SockLen Length = sizeof(Bound);
        if (getsockname(Socket, reinterpret_cast<sockaddr*>(&Bound), &Length) != 0)
        {
            return false;
        }

        OutPort = ntohs(Bound.sin_port);
        return true;
    }

    // -- state writer -----------------------------------------------------------------

    void TestStateWriter()
    {
        StateWriter Writer;
        Writer.Scene("level_01");
        Writer.State("combat");
        Writer.Screen("hud");
        Writer.Player(1240.0f, 880.0f, 0.0f, 0.0f, true, 74.0f, 320, true);
        Writer.Entity(
            91,
            "projectile",
            900.0f,
            410.0f,
            -12.4f,
            3.1f,
            true,
            22.0f,
            480,
            true,
            "flying");
        Writer.Affordance("btn_pause", "Pause", 1180.0f, 12.0f, 100.0f, 100.0f, true);

        const GameTesterCore::StateSnapshot& Snapshot = Writer.Snapshot();
        Check("statewriter: scene", std::strcmp(Snapshot.Scene, "level_01") == 0);
        Check("statewriter: state", std::strcmp(Snapshot.State, "combat") == 0);
        Check("statewriter: player", Snapshot.Player.Position.X == 1240.0f && Snapshot.Player.bHasGold);
        Check("statewriter: entity count", Snapshot.EntityCount == 1);
        Check("statewriter: entity type", std::strcmp(Snapshot.Entities[0].Type, "projectile") == 0);
        Check("statewriter: entity state", std::strcmp(Snapshot.Entities[0].State, "flying") == 0);
        Check("statewriter: affordance", std::strcmp(Snapshot.Affordances[0].Id, "btn_pause") == 0);

        StateWriter Truncating;
        const std::string Long(300, 'x');
        Truncating.Scene(Long.c_str());
        Check(
            "statewriter: truncates long strings",
            std::strlen(Truncating.Snapshot().Scene) == 127);

        StateWriter Capped;
        for (int Index = 0; Index < 100; ++Index)
        {
            Capped.Entity(Index, "x", 0.0f, 0.0f);
        }

        Check(
            "statewriter: caps entities",
            Capped.Snapshot().EntityCount == GameTesterCore::kMaxEntities);

        Capped.Reset();
        Check("statewriter: reset clears", Capped.Snapshot().EntityCount == 0);
    }

    void TestLoopback()
    {
        detail::EnsureSockets();

        detail::SocketHandle UdpSocket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        detail::SocketHandle TcpSocket = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        Check("loopback: sockets created", UdpSocket != detail::InvalidSocket && TcpSocket != detail::InvalidSocket);
        if (UdpSocket == detail::InvalidSocket || TcpSocket == detail::InvalidSocket)
        {
            return;
        }

        int UdpPort = 0;
        int TcpPort = 0;
        Check("loopback: udp bound", BindLoopback(UdpSocket, UdpPort));
        Check("loopback: tcp bound", BindLoopback(TcpSocket, TcpPort));
        Check("loopback: listening", listen(TcpSocket, 1) == 0);

        Config Settings;
        Settings.Host = "127.0.0.1";
        Settings.UdpPort = UdpPort;
        Settings.TcpPort = TcpPort;
        Settings.StateHz = 30;
        Settings.GameVersion = "0.1.0";
        Settings.DisplayWidth = 1080;
        Settings.DisplayHeight = 2400;

        Telemetry Bridge;
        Bridge.Configure(Settings);
        Bridge.SetStateProvider([](StateWriter& State)
        {
            State.Scene("conformance");
            State.State("steady");
            State.Player(100.0f, 200.0f, 5.0f, 0.0f, true, 100.0f);
            State.Entity(7, "orbiter", 300.0f, 400.0f, 1.0f, 2.0f, true, 10.0f);
        });

        Bridge.Start();

        // The first tick publishes hello/capabilities, which is what opens the TCP connection.
        Bridge.Tick(1.0 / 30.0);
        Check("loopback: tcp connect", WaitReadable(TcpSocket, 2000));

        sockaddr_in Peer = {};
        SockLen PeerLength = sizeof(Peer);
        detail::SocketHandle Connection = accept(
            TcpSocket,
            reinterpret_cast<sockaddr*>(&Peer),
            &PeerLength);
        Check("loopback: tcp accepted", Connection != detail::InvalidSocket);

        std::string TcpData;
        for (int Index = 0; Index < 20; ++Index)
        {
            Bridge.Tick(1.0 / 30.0);
            ReadAvailable(Connection, TcpData);
            SleepMs(5);
        }

        Bridge.Mark("test_mark", "from validation");
        Bridge.Event("level_complete", "level_01", 1234.0);
        Bridge.TelemetryAssert("gold_never_negative", true, "gold=10", "info");
        Bridge.EchoTouch(7, "DOWN", 540.0f, 1680.0f);

        for (int Index = 0; Index < 20; ++Index)
        {
            Bridge.Tick(1.0 / 30.0);
            ReadAvailable(Connection, TcpData);
            SleepMs(5);
        }

        std::string UdpData;
        if (WaitReadable(UdpSocket, 2000))
        {
            char Buffer[65535];
            const int Received = recv(UdpSocket, Buffer, sizeof(Buffer), 0);
            if (Received > 0)
            {
                UdpData.assign(Buffer, Buffer + Received);
            }
        }

        Bridge.Stop();

        // `bye` is flushed during Stop; read whatever landed after the last poll.
        SleepMs(50);
        ReadAvailable(Connection, TcpData);

        Check("loopback: hello", Contains(TcpData, "\"type\":\"hello\""));
        Check("loopback: engine custom", Contains(TcpData, "\"engine\":\"custom\""));
        Check("loopback: capabilities", Contains(TcpData, "\"type\":\"capabilities\""));
        Check("loopback: display", Contains(TcpData, "\"display\":{\"width\":1080,\"height\":2400}"));
        Check("loopback: mark", Contains(TcpData, "\"label\":\"test_mark\""));
        Check("loopback: event", Contains(TcpData, "\"ev\":\"level_complete\""));
        Check("loopback: assert", Contains(TcpData, "\"ok\":true"));
        Check("loopback: input echo", Contains(TcpData, "\"action\":\"DOWN\""));
        Check("loopback: bye", Contains(TcpData, "\"type\":\"bye\""));
        Check("loopback: state", Contains(UdpData, "\"type\":\"state\""));
        Check("loopback: state scene", Contains(UdpData, "\"scene\":\"conformance\""));
        Check("loopback: state entity", Contains(UdpData, "\"id\":7"));
        Check("loopback: no drops", Bridge.DroppedMessages() == 0);

        detail::CloseSocket(Connection);
        detail::CloseSocket(TcpSocket);
        detail::CloseSocket(UdpSocket);
    }

    std::string Text(const GameTesterCore::JsonWriter& Writer)
    {
        return std::string(Writer.Data(), static_cast<size_t>(Writer.Length()));
    }

    bool WriteFile(const std::string& Path, const std::string& Content)
    {
        std::FILE* File = std::fopen(Path.c_str(), "wb");
        if (File == nullptr)
        {
            return false;
        }

        const size_t Written = std::fwrite(Content.data(), 1, Content.size(), File);
        std::fclose(File);
        return Written == Content.size();
    }

    GameTesterCore::HelloInfo MakeHello()
    {
        GameTesterCore::HelloInfo Hello;
        Hello.Engine = "custom";
        Hello.EngineVersion = "c++17";
        Hello.BuildId = "custom-build";
        Hello.GameVersion = "0.1.0";
        Hello.Variant = "B";
        Hello.Seed = 8812;
        Hello.UptimeMs = 912340;
        Hello.UtcMs = 1763500000000LL;
        Hello.Abi = "unknown";
        Hello.ApiLevel = 0;
        Hello.Device = "custom";
        return Hello;
    }

    GameTesterCore::Capabilities MakeCapabilities()
    {
        GameTesterCore::Capabilities Caps;
        Caps.StateHz = 30;
        Caps.MaxEntities = 64;
        Caps.DisplayWidth = 1080;
        Caps.DisplayHeight = 2400;
        return Caps;
    }

    GameTesterCore::StateSnapshot MakeState()
    {
        GameTesterCore::StateSnapshot Snapshot;
        Snapshot.Reset();
        Snapshot.Scene = "conformance";
        Snapshot.State = "steady";
        Snapshot.Screen = "conformance";

        Snapshot.Player.Position = GameTesterCore::Vec2{1240.0, 880.0};
        Snapshot.Player.Velocity = GameTesterCore::Vec2{0.0, 0.0};
        Snapshot.Player.bHasVelocity = true;
        Snapshot.Player.Hp = 74.0;
        Snapshot.Player.Gold = 320;
        Snapshot.Player.bHasGold = true;

        GameTesterCore::EntityState& Entity = Snapshot.Entities[0];
        Entity.Id = 91;
        Entity.Type = "projectile";
        Entity.Position = GameTesterCore::Vec2{900.0, 410.0};
        Entity.Velocity = GameTesterCore::Vec2{-12.4, 3.1};
        Entity.bHasVelocity = true;
        Entity.HitRadius = 22.0;
        Entity.TtlMs = 480;
        Entity.bHasTtl = true;
        Snapshot.EntityCount = 1;

        GameTesterCore::UiAffordance& Affordance = Snapshot.Affordances[0];
        Affordance.Id = "btn_pause";
        Affordance.Label = "Pause";
        Affordance.X = 1180.0;
        Affordance.Y = 12.0;
        Affordance.Width = 100.0;
        Affordance.Height = 100.0;
        Affordance.bEnabled = true;
        Snapshot.AffordanceCount = 1;

        return Snapshot;
    }

    void EmitSamples(const std::string& Directory)
    {
        std::error_code Error;
        std::filesystem::create_directories(Directory, Error);

        char Buffer[16384];
        GameTesterCore::JsonWriter Writer(Buffer, sizeof(Buffer));

        auto Emit = [&](const char* Name, const std::string& Content)
        {
            const std::string Label = std::string("emit ") + Name;
            const std::string Path = Directory + "/" + Name + ".json";
            Check(Label.c_str(), WriteFile(Path, Content), Path);
        };

        Writer.Reset();
        GameTesterCore::WriteHello(Writer, MakeHello());
        Emit("hello", Text(Writer));

        Writer.Reset();
        GameTesterCore::WriteCapabilities(Writer, MakeCapabilities());
        Emit("capabilities", Text(Writer));

        Writer.Reset();
        GameTesterCore::WriteState(Writer, MakeState(), 912371);
        Emit("state", Text(Writer));

        GameTesterCore::PerfSample Perf;
        Perf.FrameMs = 16.8;
        Perf.Fps = 59.5;
        Perf.CpuMs = 9.1;
        Perf.GpuMs = 11.2;
        Perf.DrawCalls = 143;
        Perf.Tris = 210000;
        Perf.MemMb = 812.0;
        Writer.Reset();
        GameTesterCore::WritePerf(Writer, Perf, 912900);
        Emit("perf", Text(Writer));

        Writer.Reset();
        GameTesterCore::WriteEvent(Writer, "level_complete", "level_01", 84210.0, 913400);
        Emit("event", Text(Writer));

        Writer.Reset();
        GameTesterCore::WriteMark(Writer, "boss_phase_2", "shield dropped", 912900);
        Emit("mark", Text(Writer));

        GameTesterCore::TouchEcho Echo;
        Echo.Pointer = 7;
        Echo.X = 540.0;
        Echo.Y = 1680.0;
        Echo.EventTimeMs = 912368;
        Writer.Reset();
        GameTesterCore::WriteInputEcho(Writer, "DOWN", Echo);
        Emit("input_echo", Text(Writer));

        Writer.Reset();
        GameTesterCore::WriteAssert(Writer, "gold_never_negative", false, "gold = -12 after purchase", "high", 913500);
        Emit("assert", Text(Writer));

        Writer.Reset();
        GameTesterCore::WriteBye(Writer, 914000);
        Emit("bye", Text(Writer));
    }
}

int main(int argc, char** argv)
{
    if (argc >= 3 && std::strcmp(argv[1], "--emit") == 0)
    {
        EmitSamples(argv[2]);
        return GFailures == 0 ? 0 : 1;
    }

    TestStateWriter();
    TestLoopback();

    std::printf("\n%s\n", GFailures == 0 ? "ALL PASS" : "FAILURES");
    return GFailures == 0 ? 0 : 1;
}


