#pragma once

#include "CoreMinimal.h"
#include "GameTesterTelemetryTypes.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "GameTesterTelemetrySubsystem.generated.h"

class FGameTesterBridge;

/**
 * Blueprint-facing entry point. Created automatically with the game instance; starts the bridge
 * only when the plugin is enabled in Project Settings.
 */
UCLASS()
class GAMETESTERTELEMETRY_API UGameTesterTelemetrySubsystem : public UGameInstanceSubsystem
{
    GENERATED_BODY()

public:
    virtual void Initialize(FSubsystemCollectionBase& Collection) override;
    virtual void Deinitialize() override;

    UFUNCTION(BlueprintCallable, Category = "GameTester")
    bool IsTelemetryActive() const;

    /** Register an object implementing IGameTesterTelemetryProvider. Pass nullptr to clear. */
    UFUNCTION(BlueprintCallable, Category = "GameTester")
    void RegisterProvider(UObject* Provider);

    UFUNCTION(BlueprintCallable, Category = "GameTester")
    void UnregisterProvider(UObject* Provider);

    UFUNCTION(BlueprintCallable, Category = "GameTester")
    void Mark(const FString& Label, const FString& Note = TEXT(""));

    UFUNCTION(BlueprintCallable, Category = "GameTester")
    void Event(const FString& EventName, const FString& Level = TEXT(""), float DurationMs = 0.0f);

    UFUNCTION(BlueprintCallable, Category = "GameTester")
    void TelemetryAssert(
        const FString& Id,
        bool bOk,
        const FString& Message = TEXT(""),
        const FString& Severity = TEXT(""));

    /**
     * Forward a touch when you use your own input backend. TimeMs is on the game's monotonic clock;
     * pass a negative value to use the current time.
     */
    UFUNCTION(BlueprintCallable, Category = "GameTester")
    void EchoTouch(
        int32 PointerId,
        EGameTesterTouchPhase Phase,
        FVector2D ScreenPosition,
        double TimeMs = -1.0);

private:
    TSharedPtr<FGameTesterBridge> Bridge;
};
