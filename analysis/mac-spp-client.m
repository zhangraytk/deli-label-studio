#import <Foundation/Foundation.h>
#import <IOBluetooth/IOBluetooth.h>
#import <IOBluetooth/objc/IOBluetoothDevice.h>
#import <IOBluetooth/objc/IOBluetoothRFCOMMChannel.h>
#import <IOBluetooth/objc/IOBluetoothSDPServiceRecord.h>

@interface SPPDelegate : NSObject <IOBluetoothRFCOMMChannelDelegate>
@property(nonatomic, strong) IOBluetoothRFCOMMChannel *channel;
@property(nonatomic, assign) BOOL done;
@property(nonatomic, assign) BOOL verbose;
@property(nonatomic, strong) NSMutableData *received;
@end

@implementation SPPDelegate
- (void)rfcommChannelData:(IOBluetoothRFCOMMChannel *)channel data:(void *)dataPointer length:(size_t)length {
    NSData *data = [NSData dataWithBytes:dataPointer length:length];
    if (!self.received) self.received = [NSMutableData data];
    [self.received appendData:data];
    const unsigned char *p = data.bytes;
    NSMutableString *line = [NSMutableString stringWithFormat:@"RX %zu:", length];
    for (NSUInteger i = 0; i < data.length; i++) [line appendFormat:@" %02X", p[i]];
    printf("%s\n", line.UTF8String);
    fflush(stdout);
}
- (void)rfcommChannelOpenComplete:(IOBluetoothRFCOMMChannel *)channel status:(IOReturn)status {
    printf("CHANNEL_OPEN status=0x%08X\n", (unsigned)status); fflush(stdout);
    if (status != kIOReturnSuccess) self.done = YES;
}
- (void)rfcommChannelClosed:(IOBluetoothRFCOMMChannel *)channel {
    printf("CHANNEL_CLOSED\n"); fflush(stdout); self.done = YES;
}
@end

static void usage(void) {
    fprintf(stderr, "Usage:\n  mac-spp --scan\n  mac-spp --address AA:BB:CC:DD:EE:FF [--channel N] [--hex HEX] [--expect-hex HEX --then-hex HEX] [--brief] [--wait SEC] [--connect|--write]\n  mac-spp --name NAME [same options]\n\nDefault is dry-run: --hex is shown but not sent. Use --connect for receive-only RFCOMM; --write explicitly sends raw bytes, not a validated Q1A command. --expect-hex/--then-hex sends a second chunk only after the exact ACK bytes arrive. --brief suppresses TX hex output.\n");
}
static NSData *hexData(NSString *s) {
    NSCharacterSet *separators = [NSCharacterSet characterSetWithCharactersInString:@" \t\r\n:-"];
    NSCharacterSet *hexChars = [NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdefABCDEF"];
    NSMutableCharacterSet *allowed = [hexChars mutableCopy];
    [allowed formUnionWithCharacterSet:separators];
    if ([s rangeOfCharacterFromSet:allowed.invertedSet].location != NSNotFound) return nil;
    NSArray<NSString *> *parts = [s componentsSeparatedByCharactersInSet:separators];
    NSMutableData *out = [NSMutableData data];
    for (NSString *part in parts) {
        if (part.length == 0) continue;
        if (part.length % 2 || [part rangeOfCharacterFromSet:hexChars.invertedSet].location != NSNotFound) return nil;
        for (NSUInteger i = 0; i < part.length; i += 2) {
            unsigned value = 0;
            NSScanner *scanner = [NSScanner scannerWithString:[part substringWithRange:NSMakeRange(i, 2)]];
            if (![scanner scanHexInt:&value] || !scanner.isAtEnd) return nil;
            unsigned char byte = (unsigned char)value;
            [out appendBytes:&byte length:1];
            if (out.length > 1024 * 1024) return nil;
        }
    }
    return out.length ? out : nil;
}
static BOOL parseBoundedInt(const char *text, int minimum, int maximum, int *value) {
    if (!text || !*text) return NO;
    char *end = NULL;
    long parsed = strtol(text, &end, 10);
    if (*end != '\0' || parsed < minimum || parsed > maximum) return NO;
    *value = (int)parsed;
    return YES;
}
static BOOL receivedAck(NSData *received, NSData *expected) {
    // Messaging nil for an NSRange result can look like a match at offset zero.
    if (!received || !expected || expected.length == 0 || received.length < expected.length) return NO;
    return [received rangeOfData:expected options:0 range:NSMakeRange(0, received.length)].location != NSNotFound;
}
static BOOL receivedCancellation(NSData *received) {
    const unsigned char bytes[] = {0xFD, 0x01};
    return receivedAck(received, [NSData dataWithBytes:bytes length:sizeof(bytes)]);
}
static BOOL writeAndWait(IOBluetoothRFCOMMChannel *channel, SPPDelegate *delegate, NSData *data, NSData *expected, int timeoutSeconds, BOOL imageStage, BOOL observeFD01) {
    delegate.received = [NSMutableData data];
    const unsigned char *bytes = data.bytes;
    NSUInteger offset = 0;
    while (offset < data.length) {
        UInt16 count = (UInt16)MIN((NSUInteger)2048, data.length - offset);
        IOReturn rc = [channel writeSync:(void *)(bytes + offset) length:count];
        if (rc != kIOReturnSuccess) {
            fprintf(stderr, "write failed: 0x%08X\\n", (unsigned)rc);
            return NO;
        }
        offset += count;
    }
    if (imageStage && observeFD01) { puts("IMAGE_PAYLOAD_SENT"); fflush(stdout); }
    NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:timeoutSeconds];
    BOOL reportedFD01 = NO;
    while (YES) {
        if (!reportedFD01 && receivedCancellation(delegate.received)) {
            if (!observeFD01) {
                fprintf(stderr, "PRINT_CANCELLED: received FD 01 (vendor app cancellation event)\n");
                return NO;
            }
            puts(imageStage ? "PRINT_EVENT_FD01_IMAGE" : "PRINT_EVENT_FD01_INIT");
            fflush(stdout);
            reportedFD01 = YES;
        }
        if (receivedAck(delegate.received, expected)) return YES;
        if (delegate.done || [deadline timeIntervalSinceNow] <= 0) return NO;
        [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
    }
}
static void printHex(NSData *data, const char *label) {
    NSMutableString *line = [NSMutableString stringWithFormat:@"%s %lu:", label, (unsigned long)data.length];
    const unsigned char *p = data.bytes;
    for (NSUInteger i=0; i<data.length; i++) [line appendFormat:@" %02X", p[i]];
    puts(line.UTF8String);
}
static IOBluetoothDevice *findDevice(NSString *address, NSString *name) {
    if (address) {
        IOBluetoothDevice *direct = [IOBluetoothDevice deviceWithAddressString:address];
        if (direct) return direct;
    }
    NSArray *devices = [IOBluetoothDevice pairedDevices];
    NSMutableArray *all = [NSMutableArray arrayWithArray:devices ?: @[]];
    for (IOBluetoothDevice *d in [IOBluetoothDevice recentDevices:50] ?: @[]) if (![all containsObject:d]) [all addObject:d];
    for (IOBluetoothDevice *d in all) {
        if (address && [[[d addressString] uppercaseString] isEqualToString:[address uppercaseString]]) return d;
        if (name && [[d nameOrAddress] isEqualToString:name]) return d;
    }
    return nil;
}
int main(int argc, const char **argv) {
    @autoreleasepool {
        BOOL scan=NO, connectOnly=NO, write=NO, brief=NO, closeAfterAck=NO, observeFD01=NO; NSString *address=nil, *name=nil, *hex=nil, *thenHex=nil, *expectHex=nil, *outputFile=nil; int channel=1, waitSec=3;
        BOOL modeSeen = NO;
        for (int i=1;i<argc;i++) {
            NSString *a=[NSString stringWithUTF8String:argv[i]];
            if ([a isEqualToString:@"--scan"] && !modeSeen) { scan=YES; modeSeen=YES; }
            else if ([a isEqualToString:@"--connect"]) { if (connectOnly || write) { fprintf(stderr,"Conflicting mode\n"); return 2; } connectOnly=YES; }
            else if ([a isEqualToString:@"--write"]) { if (write || connectOnly) { fprintf(stderr,"Conflicting mode\n"); return 2; } write=YES; }
            else if ([a isEqualToString:@"--address"] && i+1<argc && !address && !name) address=[NSString stringWithUTF8String:argv[++i]];
            else if ([a isEqualToString:@"--name"] && i+1<argc && !address && !name) name=[NSString stringWithUTF8String:argv[++i]];
            else if ([a isEqualToString:@"--output-file"] && i+1<argc) outputFile=[NSString stringWithUTF8String:argv[++i]];
            else if ([a isEqualToString:@"--channel"] && i+1<argc) { if (!parseBoundedInt(argv[++i], 1, 30, &channel)) { fprintf(stderr,"Invalid RFCOMM channel (1..30)\n"); return 2; } }
            else if ([a isEqualToString:@"--wait"] && i+1<argc) { if (!parseBoundedInt(argv[++i], 0, 3600, &waitSec)) { fprintf(stderr,"Invalid wait (0..3600 seconds)\n"); return 2; } }
            else if ([a isEqualToString:@"--hex"] && i+1<argc && !hex) hex=[NSString stringWithUTF8String:argv[++i]];
            else if ([a isEqualToString:@"--then-hex"] && i+1<argc && !thenHex) thenHex=[NSString stringWithUTF8String:argv[++i]];
            else if ([a isEqualToString:@"--expect-hex"] && i+1<argc && !expectHex) expectHex=[NSString stringWithUTF8String:argv[++i]];
            else if ([a isEqualToString:@"--brief"]) brief=YES;
            else if ([a isEqualToString:@"--close-after-ack"]) closeAfterAck=YES;
            else if ([a isEqualToString:@"--observe-fd01"]) observeFD01=YES;
            else { usage(); return 2; }
        }
        if (outputFile) {
            freopen([outputFile UTF8String], "w", stdout);
            freopen([outputFile UTF8String], "a", stderr);
            setvbuf(stdout, NULL, _IONBF, 0);
            setvbuf(stderr, NULL, _IONBF, 0);
        }
        if (scan && (address || name || hex || connectOnly || write)) { usage(); return 2; }
        if (address && name) { fprintf(stderr,"Choose either --address or --name, not both\n"); return 2; }
        if (scan) {
            NSMutableArray *all=[NSMutableArray arrayWithArray:[IOBluetoothDevice pairedDevices] ?: @[]];
            for (IOBluetoothDevice *d in [IOBluetoothDevice recentDevices:50] ?: @[]) if (![all containsObject:d]) [all addObject:d];
            for (IOBluetoothDevice *d in all) {
                NSString *addr = d.addressString;
                NSString *nm = d.nameOrAddress ?: d.name ?: addr ?: @"";
                if (addr && addr.length > 0) {
                    printf("%s\t%s\n", addr.UTF8String, nm.UTF8String);
                }
            }
            return 0;
        }
        if (!address && !name) { usage(); return 2; }
        if ((write && connectOnly) || (write && !hex) || (connectOnly && hex)) { fprintf(stderr,"Conflicting mode or missing --hex\n"); return 2; }
        NSData *payload = hex ? hexData(hex) : nil;
        NSData *followPayload = thenHex ? hexData(thenHex) : nil;
        NSData *expectedAck = expectHex ? hexData(expectHex) : nil;
        if ((hex && !payload) || (thenHex && !followPayload) || (expectHex && !expectedAck)) { fprintf(stderr,"Invalid hex (use byte pairs separated by whitespace, ':' or '-')\n"); return 2; }
        if ((thenHex || expectHex) && (!write || !payload || !followPayload || !expectedAck)) { fprintf(stderr,"--expect-hex and --then-hex require --write and --hex\n"); return 2; }
        if (closeAfterAck && !followPayload) { fprintf(stderr,"--close-after-ack requires a staged write\n"); return 2; }
        if (observeFD01 && !followPayload) { fprintf(stderr,"--observe-fd01 requires a staged write\n"); return 2; }
        if (payload.length + followPayload.length > 1024 * 1024) { fprintf(stderr,"Combined payload exceeds 1 MiB\n"); return 2; }
        if (payload && !brief) printHex(payload, write ? "TX-READY" : "DRY-RUN-TX");
        if (followPayload && !brief) printHex(followPayload, "TX-AFTER-ACK");
        if (!write && !connectOnly) { puts("DRY-RUN: no RFCOMM connection/write performed; pass --connect to open read-only or --write to transmit explicitly."); return 0; }
        IOBluetoothDevice *device=findDevice(address,name);
        if (!device) { fprintf(stderr,"Device not found in paired/recent devices\n"); return 3; }
        printf("DEVICE %s %s\n", device.addressString.UTF8String, device.nameOrAddress.UTF8String);
        SPPDelegate *delegate=[SPPDelegate new]; IOBluetoothRFCOMMChannel *channelObj=nil;
        IOReturn rc=[device openRFCOMMChannelSync:&channelObj withChannelID:(BluetoothRFCOMMChannelID)channel delegate:delegate];
        if (rc != kIOReturnSuccess || !channelObj) { fprintf(stderr,"openRFCOMMChannelSync failed: 0x%08X\n",(unsigned)rc); return 4; }
        delegate.channel=channelObj; [channelObj setDelegate:delegate]; puts("CHANNEL_OPENED");
        if (payload.length) {
            if (followPayload) {
                if (!writeAndWait(channelObj, delegate, payload, expectedAck, waitSec, NO, observeFD01)) { fprintf(stderr,"ACK not confirmed; second stage was not sent\n"); [channelObj closeChannel]; return 7; }
                puts("EXPECTED_ACK_RECEIVED");
                if (!writeAndWait(channelObj, delegate, followPayload, expectedAck, waitSec, YES, observeFD01)) { fprintf(stderr, "final ACK not confirmed\n"); [channelObj closeChannel]; return 8; }
                puts("FINAL_ACK_RECEIVED");
                if (closeAfterAck) {
                    [channelObj closeChannel];
                    return 0;
                }
            } else {
                const unsigned char *bytes=payload.bytes; NSUInteger off=0;
                while (off<payload.length) { UInt16 n=(UInt16)MIN((NSUInteger)2048,payload.length-off); rc=[channelObj writeSync:(void *)(bytes+off) length:n]; if(rc!=kIOReturnSuccess){fprintf(stderr,"write failed: 0x%08X\n",(unsigned)rc); break;} off+=n; }
            }
        }
        NSDate *until=[NSDate dateWithTimeIntervalSinceNow:MAX(0,waitSec)];
        while ([until timeIntervalSinceNow]>0 && !delegate.done) { [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.1]]; }
        [channelObj closeChannel];
        return rc==kIOReturnSuccess ? 0 : 5;
    }
}
