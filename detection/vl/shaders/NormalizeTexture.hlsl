// Converts one native-sized BGRA8 SRV directly into tensor zero of the graph arena.
// A typed BGRA SRV exposes logical RGB. The lookup table preserves the exact
// floating-point values produced by CPU normalization.
Texture2D<float4> capture : register(t0);
RWStructuredBuffer<float> activation : register(u0);

cbuffer Normalization : register(b0)
{
    float4 normalized[64];
};

cbuffer ResizeGeometry : register(b1)
{
    uint2 sourceSize;
    uint2 outputSize;
    uint2 resizedSize;
    uint2 padding;
};

float normalizeByte(uint value)
{
    return normalized[value >> 2u][value & 3u];
}

[numthreads(16, 16, 1)]
void NormalizeTexture(uint3 pixel : SV_DispatchThreadID)
{
    uint width;
    uint height;
    capture.GetDimensions(width, height);
    if (pixel.x >= width || pixel.y >= height) return;
    const uint index = pixel.y * width + pixel.x;
    const uint plane = width * height;
    const uint3 rgb = uint3(round(saturate(capture.Load(int3(pixel.xy, 0)).rgb) * 255.f));
    activation[index] = normalizeByte(rgb.r);
    activation[plane + index] = normalizeByte(rgb.g);
    activation[2u * plane + index] = normalizeByte(rgb.b);
}

float3 loadBytes(uint2 position)
{
    return round(saturate(capture.Load(int3(position, 0)).rgb) * 255.f);
}

float3 resizePixel(uint2 position)
{
    precise float3 rgb;
    if (all(sourceSize == resizedSize))
    {
        const uint3 bytes = uint3(loadBytes(position));
        rgb = float3(normalizeByte(bytes.r), normalizeByte(bytes.g), normalizeByte(bytes.b));
    }
    else
    {
        // Evaluate the half-pixel coordinate as an integer quotient and remainder.
        // This preserves fractional precision for large source dimensions.
        const uint2 divisor = 2u * resizedSize;
        const int2 numerator = int2((2u * position + 1u) * sourceSize) - int2(resizedSize);
        const uint2 clipped = uint2(clamp(numerator, int2(0, 0), int2((sourceSize - 1u) * divisor)));
        const uint2 lower = clipped / divisor;
        const uint2 upper = min(lower + 1u, sourceSize - 1u);
        const float2 fraction = float2(clipped % divisor) / float2(divisor);

        const float3 topLeft = loadBytes(lower);
        const float3 topRight = loadBytes(uint2(upper.x, lower.y));
        const float3 bottomLeft = loadBytes(uint2(lower.x, upper.y));
        const float3 bottomRight = loadBytes(upper);
        const float3 top = topLeft + fraction.x * (topRight - topLeft);
        const float3 bottom = bottomLeft + fraction.x * (bottomRight - bottomLeft);
        rgb = (top + fraction.y * (bottom - top)) * (1.f / 255.f);
    }
    return rgb;
}

[numthreads(16, 16, 1)]
void ResizeTexture(uint3 pixel : SV_DispatchThreadID)
{
    if (any(pixel.xy >= outputSize)) return;
    const uint index = pixel.y * outputSize.x + pixel.x;
    const uint plane = outputSize.x * outputSize.y;
    const uint2 position = pixel.xy - padding;
    float3 rgb = normalizeByte(114u);
    if (all(pixel.xy >= padding) && all(position < resizedSize))
        rgb = resizePixel(position);
    activation[index] = rgb.r;
    activation[plane + index] = rgb.g;
    activation[2u * plane + index] = rgb.b;
}
