#pragma once

#include "CoreMinimal.h"

class FSocket;
class FInternetAddr;

/** One protocol message per datagram (UDP) or per line (TCP). */
class FGameTesterSender
{
public:
    virtual ~FGameTesterSender() = default;
    virtual bool Send(const uint8* Data, int32 Length) = 0;
    virtual void Close() = 0;
};

class FGameTesterUdpSender : public FGameTesterSender
{
public:
    FGameTesterUdpSender(const FString& Host, int32 Port);
    virtual ~FGameTesterUdpSender() override;

    virtual bool Send(const uint8* Data, int32 Length) override;
    virtual void Close() override;

private:
    FSocket* Socket = nullptr;
    TSharedPtr<FInternetAddr> Address;
};

/**
 * Newline-delimited JSON with a lazy reconnect. Connect runs on the sender thread, so the game
 * thread never blocks on the network.
 */
class FGameTesterTcpSender : public FGameTesterSender
{
public:
    FGameTesterTcpSender(const FString& InHost, int32 InPort);
    virtual ~FGameTesterTcpSender() override;

    virtual bool Send(const uint8* Data, int32 Length) override;
    virtual void Close() override;

private:
    bool EnsureConnected();
    void Teardown();

    FString Host;
    int32 Port = 0;
    FSocket* Socket = nullptr;
    double NextAttemptSeconds = 0.0;
};
