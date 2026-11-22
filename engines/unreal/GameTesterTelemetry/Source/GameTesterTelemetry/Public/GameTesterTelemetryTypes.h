#pragma once

#include "CoreMinimal.h"
#include "UObject/Interface.h"
#include "GameTesterTelemetryTypes.generated.h"

UENUM(BlueprintType)
enum class EGameTesterTouchPhase : uint8
{
    Down,
    Move,
    Up,
    Cancel
};

USTRUCT(BlueprintType)
struct FGameTesterPlayerState
{
    GENERATED_BODY()

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FVector2D Position = FVector2D::ZeroVector;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FVector2D Velocity = FVector2D::ZeroVector;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    bool bHasVelocity = false;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    float Hp = 0.0f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    int32 Gold = 0;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    bool bHasGold = false;
};

USTRUCT(BlueprintType)
struct FGameTesterEntityState
{
    GENERATED_BODY()

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    int32 Id = 0;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString Type;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FVector2D Position = FVector2D::ZeroVector;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FVector2D Velocity = FVector2D::ZeroVector;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    bool bHasVelocity = false;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    float HitRadius = 0.0f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    int32 TtlMs = 0;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    bool bHasTtl = false;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString State;
};

USTRUCT(BlueprintType)
struct FGameTesterUiAffordance
{
    GENERATED_BODY()

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString Id;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString Label;

    /** X, Y, Width, Height in guest screen pixels. */
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FVector4 Bounds = FVector4(0.0, 0.0, 0.0, 0.0);

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    bool bEnabled = true;
};

USTRUCT(BlueprintType)
struct FGameTesterStateSnapshot
{
    GENERATED_BODY()

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString Scene;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString State;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FString Screen;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    FGameTesterPlayerState Player;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    TArray<FGameTesterEntityState> Entities;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester")
    TArray<FGameTesterUiAffordance> Affordances;

    void Reset()
    {
        Scene.Reset();
        State.Reset();
        Screen.Reset();
        Player = FGameTesterPlayerState();
        Entities.Reset();
        Affordances.Reset();
    }
};

USTRUCT(BlueprintType)
struct FGameTesterCapabilities
{
    GENERATED_BODY()

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bEntities = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bEntityVelocity = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bEntityHitbox = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bUiAffordances = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bFrameTiming = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bInputEcho = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bMarks = true;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") bool bRngSeed = false;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") int32 MaxEntities = 64;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") int32 StateHz = 30;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") int32 DisplayWidth = 0;
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "GameTester") int32 DisplayHeight = 0;
};

UINTERFACE(MinimalAPI, BlueprintType)
class UGameTesterTelemetryProvider : public UInterface
{
    GENERATED_BODY()
};

/** Implemented by the game (C++ or Blueprint) to describe its state to the tester. */
class GAMETESTERTELEMETRY_API IGameTesterTelemetryProvider
{
    GENERATED_BODY()

public:
    UFUNCTION(BlueprintNativeEvent, BlueprintCallable, Category = "GameTester")
    void FillTelemetryCapabilities(FGameTesterCapabilities& Capabilities);

    UFUNCTION(BlueprintNativeEvent, BlueprintCallable, Category = "GameTester")
    void FillTelemetryState(FGameTesterStateSnapshot& Snapshot);
};
