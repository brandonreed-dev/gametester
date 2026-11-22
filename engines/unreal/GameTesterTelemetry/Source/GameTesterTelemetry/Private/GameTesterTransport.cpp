#include "GameTesterTransport.h"

#include "SocketSubsystem.h"
#include "Sockets.h"

namespace
{
    TSharedPtr<FInternetAddr> MakeAddress(const FString& Host, int32 Port)
    {
        ISocketSubsystem* Subsystem = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
        if (Subsystem == nullptr)
        {
            return nullptr;
        }

        TSharedPtr<FInternetAddr> Address = Subsystem->CreateInternetAddr();
        bool bValid = false;
        Address->SetIp(*Host, bValid);
        if (!bValid)
        {
            Address->SetIp(TEXT("127.0.0.1"), bValid);
        }

        Address->SetPort(Port);
        return Address;
    }
}

// -- UDP ----------------------------------------------------------------------------------

FGameTesterUdpSender::FGameTesterUdpSender(const FString& Host, int32 Port)
{
    ISocketSubsystem* Subsystem = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
    if (Subsystem == nullptr)
    {
        return;
    }

    Address = MakeAddress(Host, Port);
    Socket = Subsystem->CreateSocket(NAME_DGram, TEXT("GameTesterUdp"), false);
    if (Socket != nullptr)
    {
        Socket->SetNonBlocking(false);
        int32 NewSize = 0;
        Socket->SetSendBufferSize(256 * 1024, NewSize);
    }
}

FGameTesterUdpSender::~FGameTesterUdpSender()
{
    Close();
}

bool FGameTesterUdpSender::Send(const uint8* Data, int32 Length)
{
    if (Socket == nullptr || !Address.IsValid())
    {
        return false;
    }

    int32 Sent = 0;
    const bool bOk = Socket->SendTo(Data, Length, Sent, *Address);
    return bOk && Sent == Length;
}

void FGameTesterUdpSender::Close()
{
    if (Socket != nullptr)
    {
        ISocketSubsystem* Subsystem = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
        Socket->Close();
        if (Subsystem != nullptr)
        {
            Subsystem->DestroySocket(Socket);
        }

        Socket = nullptr;
    }
}

// -- TCP ----------------------------------------------------------------------------------

FGameTesterTcpSender::FGameTesterTcpSender(const FString& InHost, int32 InPort)
    : Host(InHost)
    , Port(InPort)
{
}

FGameTesterTcpSender::~FGameTesterTcpSender()
{
    Close();
}

bool FGameTesterTcpSender::EnsureConnected()
{
    if (Socket != nullptr)
    {
        return true;
    }

    const double Now = FPlatformTime::Seconds();
    if (Now < NextAttemptSeconds)
    {
        return false;
    }

    ISocketSubsystem* Subsystem = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
    if (Subsystem == nullptr)
    {
        return false;
    }

    TSharedPtr<FInternetAddr> Address = MakeAddress(Host, Port);
    FSocket* NewSocket = Subsystem->CreateSocket(NAME_Stream, TEXT("GameTesterTcp"), false);
    if (NewSocket == nullptr)
    {
        NextAttemptSeconds = Now + 2.0;
        return false;
    }

    NewSocket->SetNoDelay(true);
    NewSocket->SetNonBlocking(false);

    if (!NewSocket->Connect(*Address))
    {
        Subsystem->DestroySocket(NewSocket);
        NextAttemptSeconds = Now + 2.0;
        return false;
    }

    Socket = NewSocket;
    return true;
}

bool FGameTesterTcpSender::Send(const uint8* Data, int32 Length)
{
    if (!EnsureConnected())
    {
        return false;
    }

    int32 Sent = 0;
    if (!Socket->Send(Data, Length, Sent) || Sent != Length)
    {
        Teardown();
        NextAttemptSeconds = FPlatformTime::Seconds() + 2.0;
        return false;
    }

    return true;
}

void FGameTesterTcpSender::Close()
{
    Teardown();
}

void FGameTesterTcpSender::Teardown()
{
    if (Socket != nullptr)
    {
        ISocketSubsystem* Subsystem = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
        Socket->Close();
        if (Subsystem != nullptr)
        {
            Subsystem->DestroySocket(Socket);
        }

        Socket = nullptr;
    }
}
