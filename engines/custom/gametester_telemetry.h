// GameTester telemetry for custom engines — header-only C++17.
//
// Protocol v1 over UDP (state, perf) and TCP (hello, events, marks, asserts, input echo).
// The wire format lives in core/ (shared with the Unreal plugin, byte-identical, drift-checked).
//
// Threading contract:
//   * Configure, SetStateProvider, SetCapabilitiesProvider, Tick, Mark, Event, TelemetryAssert and
//     EchoTouch are called from the game/main thread only;
//   * the sender thread is owned by Telemetry and never touches your data.
//
// Usage:
//   GameTester::Telemetry Telemetry;
//   Telemetry.Configure({.Host = "10.0.2.2"});
//   Telemetry.SetStateProvider([&](GameTester::StateWriter& State) {
//       State.Scene("level_01");
//       State.Player(x, y, vx, vy, /*bHasVelocity*/ true, /*hp*/ 74.f);
//   });
//   Telemetry.Start();
//   // each frame:
//   Telemetry.Tick(DeltaSeconds);
//   // on shutdown:
//   Telemetry.Stop();

#pragma once

#include "core/GameTesterCore.h"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#if defined(_MSC_VER)
#pragma comment(lib, "ws2_32.lib")
#endif
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

namespace GameTester
{
    struct Config
    {
        std::string Host = "127.0.0.1";
        int UdpPort = 9871;
        int TcpPort = 9872;
        int StateHz = 30;
        bool bSendPerf = true;
        bool bEnableInputEcho = true;
        std::string Variant = "B";
        std::string GameVersion = "0.0.0";
        int Seed = 0;
        int DisplayWidth = 0;
        int DisplayHeight = 0;
    };

    /**
     * Fills a fixed-capacity snapshot. Strings are copied into stable buffers, so callers may pass
     * temporaries. Mirrors the USTRUCT used by the Unreal plugin.
     */
    class StateWriter
    {
    public:
        StateWriter()
        {
            Reset();
        }

        void Reset()
        {
            Snapshot_.Reset();
        }

        void Scene(const char* Value)
        {
            Copy(Value, Scene_, sizeof(Scene_));
            Snapshot_.Scene = Value != nullptr ? Scene_ : nullptr;
        }

        void State(const char* Value)
        {
            Copy(Value, State_, sizeof(State_));
            Snapshot_.State = Value != nullptr ? State_ : nullptr;
        }

        void Screen(const char* Value)
        {
            Copy(Value, Screen_, sizeof(Screen_));
            Snapshot_.Screen = Value != nullptr ? Screen_ : nullptr;
        }

        void Player(
            float X,
            float Y,
            float VelocityX = 0.0f,
            float VelocityY = 0.0f,
            bool bHasVelocity = false,
            float Hp = 0.0f,
            int Gold = 0,
            bool bHasGold = false)
        {
            GameTesterCore::PlayerState& Player = Snapshot_.Player;
            Player.Position = GameTesterCore::Vec2{X, Y};
            Player.Velocity = GameTesterCore::Vec2{VelocityX, VelocityY};
            Player.bHasVelocity = bHasVelocity;
            Player.Hp = Hp;
            Player.Gold = Gold;
            Player.bHasGold = bHasGold;
        }

        void Entity(
            int32_t Id,
            const char* Type,
            float X,
            float Y,
            float VelocityX = 0.0f,
            float VelocityY = 0.0f,
            bool bHasVelocity = false,
            float HitRadius = 0.0f,
            int32_t TtlMs = 0,
            bool bHasTtl = false,
            const char* State = nullptr)
        {
            if (Snapshot_.EntityCount >= GameTesterCore::kMaxEntities)
            {
                return;
            }

            const int32_t Index = Snapshot_.EntityCount++;
            GameTesterCore::EntityState& Entity = Snapshot_.Entities[Index];
            Entity = GameTesterCore::EntityState();

            Entity.Id = Id;
            Copy(Type, EntityType_[Index], sizeof(EntityType_[Index]));
            Entity.Type = EntityType_[Index];
            Entity.Position = GameTesterCore::Vec2{X, Y};
            Entity.Velocity = GameTesterCore::Vec2{VelocityX, VelocityY};
            Entity.bHasVelocity = bHasVelocity;
            Entity.HitRadius = HitRadius;
            Entity.TtlMs = TtlMs;
            Entity.bHasTtl = bHasTtl;

            if (State != nullptr)
            {
                Copy(State, EntityState_[Index], sizeof(EntityState_[Index]));
                Entity.State = EntityState_[Index];
            }
        }

        void Affordance(
            const char* Id,
            const char* Label,
            float X,
            float Y,
            float Width,
            float Height,
            bool bEnabled = true)
        {
            if (Snapshot_.AffordanceCount >= GameTesterCore::kMaxAffordances)
            {
                return;
            }

            const int32_t Index = Snapshot_.AffordanceCount++;
            GameTesterCore::UiAffordance& Affordance = Snapshot_.Affordances[Index];
            Affordance = GameTesterCore::UiAffordance();

            Copy(Id, AffordanceId_[Index], sizeof(AffordanceId_[Index]));
            Affordance.Id = AffordanceId_[Index];
            Copy(Label, AffordanceLabel_[Index], sizeof(AffordanceLabel_[Index]));
            Affordance.Label = AffordanceLabel_[Index][0] != '\0' ? AffordanceLabel_[Index] : nullptr;
            Affordance.X = X;
            Affordance.Y = Y;
            Affordance.Width = Width;
            Affordance.Height = Height;
            Affordance.bEnabled = bEnabled;
        }

        const GameTesterCore::StateSnapshot& Snapshot() const
        {
            return Snapshot_;
        }

    private:
        static void Copy(const char* Source, char* Destination, size_t Size)
        {
            if (Destination == nullptr || Size == 0)
            {
                return;
            }

            if (Source == nullptr)
            {
                Destination[0] = '\0';
                return;
            }

            size_t Index = 0;
            for (; Index + 1 < Size && Source[Index] != '\0'; ++Index)
            {
                Destination[Index] = Source[Index];
            }

            Destination[Index] = '\0';
        }

        GameTesterCore::StateSnapshot Snapshot_;
        char Scene_[128] = {};
        char State_[64] = {};
        char Screen_[128] = {};
        char EntityType_[GameTesterCore::kMaxEntities][64] = {};
        char EntityState_[GameTesterCore::kMaxEntities][64] = {};
        char AffordanceId_[GameTesterCore::kMaxAffordances][64] = {};
        char AffordanceLabel_[GameTesterCore::kMaxAffordances][64] = {};
    };

    namespace detail
    {
#if defined(_WIN32)
        using SocketHandle = SOCKET;
        constexpr SocketHandle InvalidSocket = INVALID_SOCKET;
#else
        using SocketHandle = int;
        constexpr SocketHandle InvalidSocket = -1;
#endif

        inline double NowSeconds()
        {
            return std::chrono::duration<double>(
                       std::chrono::steady_clock::now().time_since_epoch())
                .count();
        }

        inline void EnsureSockets()
        {
#if defined(_WIN32)
            static std::once_flag Flag;
            std::call_once(Flag, [] {
                WSADATA Data;
                WSAStartup(MAKEWORD(2, 2), &Data);
            });
#endif
        }

        inline void CloseSocket(SocketHandle Socket)
        {
            if (Socket == InvalidSocket)
            {
                return;
            }
#if defined(_WIN32)
            closesocket(Socket);
#else
            close(Socket);
#endif
        }

        inline void FillAddress(const std::string& Host, int Port, sockaddr_in& Out)
        {
            std::memset(&Out, 0, sizeof(Out));
            Out.sin_family = AF_INET;
            Out.sin_port = htons(static_cast<uint16_t>(Port));
            if (inet_pton(AF_INET, Host.c_str(), &Out.sin_addr) != 1)
            {
                inet_pton(AF_INET, "127.0.0.1", &Out.sin_addr);
            }
        }

        class UdpSender
        {
        public:
            UdpSender(const std::string& Host, int Port)
            {
                EnsureSockets();
                Address_ = {};
                FillAddress(Host, Port, Address_);
                Socket_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
            }

            ~UdpSender()
            {
                Close();
            }

            bool Send(const uint8_t* Data, int32_t Length)
            {
                if (Socket_ == InvalidSocket)
                {
                    return false;
                }

                const int Sent = static_cast<int>(sendto(
                    Socket_,
                    reinterpret_cast<const char*>(Data),
                    Length,
                    0,
                    reinterpret_cast<const sockaddr*>(&Address_),
                    sizeof(Address_)));

                return Sent == Length;
            }

            void Close()
            {
                CloseSocket(Socket_);
                Socket_ = InvalidSocket;
            }

        private:
            SocketHandle Socket_ = InvalidSocket;
            sockaddr_in Address_ = {};
        };

        class TcpSender
        {
        public:
            TcpSender(std::string Host, int Port)
                : Host_(std::move(Host))
                , Port_(Port)
            {
            }

            ~TcpSender()
            {
                Close();
            }

            bool Send(const uint8_t* Data, int32_t Length)
            {
                if (!EnsureConnected())
                {
                    return false;
                }

                const int Sent = static_cast<int>(
                    send(Socket_, reinterpret_cast<const char*>(Data), Length, 0));

                if (Sent != Length)
                {
                    Close();
                    NextAttemptSeconds_ = NowSeconds() + 2.0;
                    return false;
                }

                return true;
            }

            void Close()
            {
                CloseSocket(Socket_);
                Socket_ = InvalidSocket;
            }

        private:
            bool EnsureConnected()
            {
                if (Socket_ != InvalidSocket)
                {
                    return true;
                }

                const double Now = NowSeconds();
                if (Now < NextAttemptSeconds_)
                {
                    return false;
                }

                EnsureSockets();
                SocketHandle NewSocket = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
                if (NewSocket == InvalidSocket)
                {
                    NextAttemptSeconds_ = Now + 2.0;
                    return false;
                }

                int Flag = 1;
                setsockopt(
                    NewSocket,
                    IPPROTO_TCP,
                    TCP_NODELAY,
                    reinterpret_cast<const char*>(&Flag),
                    sizeof(Flag));

                sockaddr_in Address = {};
                FillAddress(Host_, Port_, Address);
                if (connect(
                        NewSocket,
                        reinterpret_cast<const sockaddr*>(&Address),
                        sizeof(Address)) != 0)
                {
                    CloseSocket(NewSocket);
                    NextAttemptSeconds_ = Now + 2.0;
                    return false;
                }

                Socket_ = NewSocket;
                return true;
            }

            std::string Host_;
            int Port_ = 0;
            SocketHandle Socket_ = InvalidSocket;
            double NextAttemptSeconds_ = 0.0;
        };

        struct Message
        {
            std::vector<uint8_t> Bytes;
            int32_t Length = 0;
        };

        /** Bounded queue with a buffer pool. Push never blocks; overflow returns the buffer. */
        class Outbox
        {
        public:
            explicit Outbox(int Capacity)
                : Capacity_(Capacity > 0 ? Capacity : 1)
            {
            }

            ~Outbox()
            {
                for (Message* Item : Queue_)
                {
                    delete Item;
                }

                for (Message* Item : Pool_)
                {
                    delete Item;
                }
            }

            Message* Acquire()
            {
                std::lock_guard<std::mutex> Lock(Mutex_);
                if (!Pool_.empty())
                {
                    Message* Item = Pool_.back();
                    Pool_.pop_back();
                    return Item;
                }

                return new Message();
            }

            bool Push(Message* Item)
            {
                if (Item == nullptr)
                {
                    return false;
                }

                std::lock_guard<std::mutex> Lock(Mutex_);
                if (static_cast<int>(Queue_.size()) >= Capacity_)
                {
                    Pool_.push_back(Item);
                    return false;
                }

                Queue_.push_back(Item);
                Condition_.notify_one();
                return true;
            }

            bool Pop(Message*& Out, int WaitMs)
            {
                std::unique_lock<std::mutex> Lock(Mutex_);
                Condition_.wait_for(
                    Lock,
                    std::chrono::milliseconds(WaitMs),
                    [this] { return !Queue_.empty(); });

                if (Queue_.empty())
                {
                    return false;
                }

                Out = Queue_.front();
                Queue_.pop_front();
                return true;
            }

            void Release(Message* Item)
            {
                if (Item == nullptr)
                {
                    return;
                }

                Item->Length = 0;
                std::lock_guard<std::mutex> Lock(Mutex_);
                Pool_.push_back(Item);
            }

        private:
            std::mutex Mutex_;
            std::condition_variable Condition_;
            std::deque<Message*> Queue_;
            std::vector<Message*> Pool_;
            int Capacity_ = 1;
        };
    }

    /**
     * The bridge. One instance per process; call Start once the state provider is set, Tick every
     * frame, and Stop before shutdown so `bye` is delivered.
     */
    class Telemetry
    {
    public:
        Telemetry()
            : Writer_(JsonBuffer_, sizeof(JsonBuffer_))
        {
        }

        ~Telemetry()
        {
            Stop();
        }

        Telemetry(const Telemetry&) = delete;
        Telemetry& operator=(const Telemetry&) = delete;

        void Configure(const Config& InConfig)
        {
            Config_ = InConfig;
        }

        void SetStateProvider(std::function<void(StateWriter&)> Provider)
        {
            StateProvider_ = std::move(Provider);
        }

        void SetCapabilitiesProvider(std::function<void(GameTesterCore::Capabilities&)> Provider)
        {
            CapabilitiesProvider_ = std::move(Provider);
        }

        bool Start()
        {
            if (Running_.load())
            {
                return true;
            }

            StartSeconds_ = detail::NowSeconds();
            LastTickSeconds_ = StartSeconds_;
            LastDeltaSeconds_ = 0.0;
            StateAccumulator_ = 0.0;
            PerfAccumulator_ = 0.0;
            bHelloSent_ = false;
            bCapabilitiesSent_ = false;

            Udp_.reset(new detail::UdpSender(Config_.Host, Config_.UdpPort));
            Tcp_.reset(new detail::TcpSender(Config_.Host, Config_.TcpPort));
            StateOutbox_.reset(new detail::Outbox(256));
            ReliableOutbox_.reset(new detail::Outbox(64));

            Running_.store(true);
            Sender_ = std::thread([this] { SenderLoop(); });
            return true;
        }

        void Stop()
        {
            if (!Running_.load())
            {
                Cleanup();
                return;
            }

            BeginMessage();
            GameTesterCore::WriteBye(Writer_, NowMs());
            EndMessage(true);

            // Give the sender thread a moment to flush the reliable queue (including `bye`).
            std::this_thread::sleep_for(std::chrono::milliseconds(50));

            Running_.store(false);
            if (Sender_.joinable())
            {
                Sender_.join();
            }

            Cleanup();
        }

        /** Call once per frame. DeltaSeconds <= 0 derives it from the steady clock. */
        void Tick(double DeltaSeconds = -1.0)
        {
            if (!Running_.load())
            {
                return;
            }

            const double Now = detail::NowSeconds();
            if (DeltaSeconds <= 0.0)
            {
                DeltaSeconds = Now - LastTickSeconds_;
            }

            LastTickSeconds_ = Now;
            LastDeltaSeconds_ = DeltaSeconds;

            if (!bHelloSent_)
            {
                PublishHello();
                bHelloSent_ = true;
            }

            if (!bCapabilitiesSent_)
            {
                PublishCapabilities();
                bCapabilitiesSent_ = true;
            }

            const int Hz = ClampInt(Config_.StateHz, 1, 60);
            const double Interval = 1.0 / static_cast<double>(Hz);

            StateAccumulator_ += DeltaSeconds;
            if (StateAccumulator_ >= Interval)
            {
                StateAccumulator_ = 0.0;
                PublishState();
            }

            if (Config_.bSendPerf)
            {
                PerfAccumulator_ += DeltaSeconds;
                if (PerfAccumulator_ >= 1.0)
                {
                    PerfAccumulator_ = 0.0;
                    PublishPerf();
                }
            }
        }

        void Mark(const char* Label, const char* Note = nullptr)
        {
            if (!Running_.load() || Label == nullptr)
            {
                return;
            }

            BeginMessage();
            GameTesterCore::WriteMark(Writer_, Label, Note, NowMs());
            EndMessage(true);
        }

        void Event(const char* Name, const char* Level = nullptr, double DurationMs = 0.0)
        {
            if (!Running_.load() || Name == nullptr)
            {
                return;
            }

            BeginMessage();
            GameTesterCore::WriteEvent(Writer_, Name, Level, DurationMs, NowMs());
            EndMessage(true);
        }

        void TelemetryAssert(
            const char* Id,
            bool bOk,
            const char* Message = nullptr,
            const char* Severity = nullptr)
        {
            if (!Running_.load() || Id == nullptr)
            {
                return;
            }

            BeginMessage();
            GameTesterCore::WriteAssert(Writer_, Id, bOk, Message, Severity, NowMs());
            EndMessage(true);
        }

        void EchoTouch(
            int PointerId,
            const char* Action,
            float X,
            float Y,
            double TimeMs = -1.0)
        {
            if (!Running_.load() || !Config_.bEnableInputEcho)
            {
                return;
            }

            GameTesterCore::TouchEcho Echo;
            Echo.Pointer = PointerId;
            Echo.X = X;
            Echo.Y = Y;
            Echo.EventTimeMs = TimeMs >= 0.0 ? static_cast<int64_t>(TimeMs) : NowMs();

            BeginMessage();
            GameTesterCore::WriteInputEcho(Writer_, Action != nullptr ? Action : "DOWN", Echo);
            EndMessage(true);
        }

        bool IsRunning() const
        {
            return Running_.load();
        }

        uint64_t DroppedMessages() const
        {
            return Dropped_.load();
        }

    private:
        void PublishHello()
        {
            const auto Now = std::chrono::system_clock::now();
            const int64_t UtcMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                                      Now.time_since_epoch())
                                      .count();

            GameTesterCore::HelloInfo Hello;
            Hello.Engine = "custom";
            Hello.EngineVersion = "c++17";
            Hello.BuildId = "custom-build";
            Hello.GameVersion = Config_.GameVersion.c_str();
            Hello.Variant = Config_.Variant.c_str();
            Hello.Seed = Config_.Seed;
            Hello.UptimeMs = NowMs();
            Hello.UtcMs = UtcMs;
            Hello.Abi = "unknown";
            Hello.ApiLevel = 0;
            Hello.Device = "custom";

            BeginMessage();
            GameTesterCore::WriteHello(Writer_, Hello);
            EndMessage(true);
        }

        void PublishCapabilities()
        {
            GameTesterCore::Capabilities Caps;
            if (CapabilitiesProvider_)
            {
                CapabilitiesProvider_(Caps);
            }

            if (!Config_.bEnableInputEcho)
            {
                Caps.bInputEcho = false;
            }

            Caps.StateHz = ClampInt(Config_.StateHz, 1, 60);
            Caps.MaxEntities = ClampInt(
                Caps.MaxEntities,
                0,
                static_cast<int>(GameTesterCore::kMaxEntities));
            Caps.DisplayWidth = Config_.DisplayWidth;
            Caps.DisplayHeight = Config_.DisplayHeight;

            BeginMessage();
            GameTesterCore::WriteCapabilities(Writer_, Caps);
            EndMessage(true);
        }

        void PublishState()
        {
            State_.Reset();
            if (StateProvider_)
            {
                StateProvider_(State_);
            }

            if (State_.Snapshot().Scene == nullptr)
            {
                State_.Scene("unknown");
            }

            BeginMessage();
            GameTesterCore::WriteState(Writer_, State_.Snapshot(), NowMs());
            EndMessage(false);
        }

        void PublishPerf()
        {
            GameTesterCore::PerfSample Perf;
            Perf.FrameMs = LastDeltaSeconds_ * 1000.0;
            Perf.Fps = LastDeltaSeconds_ > 0.0 ? 1.0 / LastDeltaSeconds_ : 0.0;

            BeginMessage();
            GameTesterCore::WritePerf(Writer_, Perf, NowMs());
            EndMessage(false);
        }

        void BeginMessage()
        {
            Writer_.Reset();
        }

        void EndMessage(bool bReliable)
        {
            if (Writer_.Overflowed() || Writer_.Length() <= 0)
            {
                return;
            }

            detail::Outbox* Box = bReliable ? ReliableOutbox_.get() : StateOutbox_.get();
            if (Box == nullptr)
            {
                return;
            }

            detail::Message* Item = Box->Acquire();
            if (Item == nullptr)
            {
                return;
            }

            if (static_cast<int32_t>(Item->Bytes.size()) < Writer_.Length())
            {
                Item->Bytes.resize(static_cast<size_t>(Writer_.Length()));
            }

            std::memcpy(
                Item->Bytes.data(),
                Writer_.Data(),
                static_cast<size_t>(Writer_.Length()));
            Item->Length = Writer_.Length();

            if (!Box->Push(Item))
            {
                Dropped_.fetch_add(1, std::memory_order_relaxed);
            }
        }

        void SenderLoop()
        {
            while (Running_.load())
            {
                bool Worked = Drain(StateOutbox_.get(), Udp_.get());
                Worked = Drain(ReliableOutbox_.get(), Tcp_.get()) || Worked;

                if (!Worked)
                {
                    std::this_thread::sleep_for(std::chrono::milliseconds(2));
                }
            }

            Drain(StateOutbox_.get(), Udp_.get());
            Drain(ReliableOutbox_.get(), Tcp_.get());
        }

        template <typename SenderType>
        static bool Drain(detail::Outbox* Box, SenderType* Sender)
        {
            if (Box == nullptr || Sender == nullptr)
            {
                return false;
            }

            bool Worked = false;
            detail::Message* Item = nullptr;

            while (Box->Pop(Item, Worked ? 0 : 5))
            {
                Worked = true;
                Sender->Send(Item->Bytes.data(), Item->Length);
                Box->Release(Item);
                Item = nullptr;
            }

            return Worked;
        }

        int64_t NowMs() const
        {
            return static_cast<int64_t>((detail::NowSeconds() - StartSeconds_) * 1000.0);
        }

        static int ClampInt(int Value, int Low, int High)
        {
            if (Value < Low)
            {
                return Low;
            }

            if (Value > High)
            {
                return High;
            }

            return Value;
        }

        void Cleanup()
        {
            Sender_ = std::thread();
            StateOutbox_.reset();
            ReliableOutbox_.reset();
            Udp_.reset();
            Tcp_.reset();
        }

        Config Config_;

        // JsonBuffer_ must be declared before Writer_, which stores its address.
        char JsonBuffer_[16384] = {};
        GameTesterCore::JsonWriter Writer_;

        StateWriter State_;
        std::function<void(StateWriter&)> StateProvider_;
        std::function<void(GameTesterCore::Capabilities&)> CapabilitiesProvider_;

        std::unique_ptr<detail::UdpSender> Udp_;
        std::unique_ptr<detail::TcpSender> Tcp_;
        std::unique_ptr<detail::Outbox> StateOutbox_;
        std::unique_ptr<detail::Outbox> ReliableOutbox_;
        std::thread Sender_;

        std::atomic<bool> Running_{false};
        std::atomic<uint64_t> Dropped_{0};

        bool bHelloSent_ = false;
        bool bCapabilitiesSent_ = false;
        double StartSeconds_ = 0.0;
        double LastTickSeconds_ = 0.0;
        double LastDeltaSeconds_ = 0.0;
        double StateAccumulator_ = 0.0;
        double PerfAccumulator_ = 0.0;
    };
}
