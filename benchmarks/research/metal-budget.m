#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
int main(void) { @autoreleasepool { id<MTLDevice> d=MTLCreateSystemDefaultDevice(); if(!d) return 1; printf("device=%s\nrecommended_working_set_bytes=%llu\nmax_buffer_bytes=%llu\n", d.name.UTF8String, (unsigned long long)d.recommendedMaxWorkingSetSize, (unsigned long long)d.maxBufferLength); } return 0; }
