#pragma once

#include "CoreMinimal.h"
#include "Engine/DeveloperSettings.h"
#include "GameTesterTelemetrySettings.generated.h"

/**
 * Project Settings → Plugins → GameTester Telemetry.
 *
 * The plugin is meant to be enabled only for instrumented builds (variants A and B). For a
 * release/blackbox build, disable the plugin or clear bEnabled — there is no runtime cost then.
 */
UCLASS(config = Game, defaultconfig, meta = (DisplayName = "GameTester Telemetry"))
class GAMETESTERTELEMETRY_API UGameTesterTelemetrySettings : public UDeveloperSettings
{
    GENERATED_BODY()

public:
    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    bool bEnabled = true;

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    FString HostOverride;

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    int32 UdpPort = 9871;

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    int32 TcpPort = 9872;

    UPROPERTY(EditAnywhere, config, Category = "Telemetry", meta = (ClampMin = "1.0", ClampMax = "60.0"))
    float StateHz = 30.0f;

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    bool bSendPerf = true;

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    bool bEnableInputEcho = true;

    /** Build variant A–D from SPEC ADR-001. B is a release build with telemetry. */
    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    FString Variant = TEXT("B");

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    FString GameVersion = TEXT("0.0.0");

    UPROPERTY(EditAnywhere, config, Category = "Telemetry")
    int32 Seed = 0;

    FString ResolveHost() const
    {
        if (!HostOverride.IsEmpty())
        {
            return HostOverride;
        }

        // The Android emulator maps 10.0.2.2 to the host loopback; a physical device uses adb reverse.
#if PLATFORM_ANDROID
        return TEXT("10.0.2.2");
#else
        return TEXT("127.0.0.1");
#endif
    }

    virtual FName GetCategoryName() const override
    {
        return TEXT("Plugins");
    }
};
