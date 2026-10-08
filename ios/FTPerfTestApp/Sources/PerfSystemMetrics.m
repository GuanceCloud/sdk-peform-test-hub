#import "PerfSystemMetrics.h"
#import <dirent.h>
#import <errno.h>
#import <fcntl.h>
#import <net/if.h>
#import <ifaddrs.h>
#import <sys/resource.h>
#import <sys/stat.h>
#import <mach/mach.h>

@implementation PerfSystemMetrics
+ (double)processCPUSeconds {
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage) != 0) return -1;
    return usage.ru_utime.tv_sec + usage.ru_utime.tv_usec / 1e6 + usage.ru_stime.tv_sec + usage.ru_stime.tv_usec / 1e6;
}
+ (NSDictionary *)processSnapshot {
    double cpu = self.processCPUSeconds;
    task_vm_info_data_t vm = {0}; mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    BOOL memoryAvailable = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vm, &count) == KERN_SUCCESS;
    thread_act_array_t threads; mach_msg_type_number_t threadCount = 0;
    BOOL threadsAvailable = task_threads(mach_task_self(), &threads, &threadCount) == KERN_SUCCESS;
    if (threadsAvailable) {
        for (mach_msg_type_number_t i = 0; i < threadCount; i++) mach_port_deallocate(mach_task_self(), threads[i]);
        vm_deallocate(mach_task_self(), (vm_address_t)threads, threadCount * sizeof(thread_t));
    }
    NSURL *documents = [NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    id database = documents ? [self databaseBytesAtURL:[documents URLByAppendingPathComponent:@"ZYFMDB.sqlite"]] : NSNull.null;
    return @{@"cpu_core_count":@(NSProcessInfo.processInfo.activeProcessorCount),
        @"cpu_process_ms":cpu >= 0 ? @(cpu*1000) : NSNull.null,
        @"memory_phys_footprint_bytes":memoryAvailable ? @(vm.phys_footprint) : NSNull.null,
        @"memory_resident_bytes":memoryAvailable ? @(vm.resident_size) : NSNull.null,
        @"thread_count":threadsAvailable ? @(threadCount) : NSNull.null,
        @"fd_count":self.fileDescriptorCount,
        @"disk_sdk_database_bytes":database,
        @"disk_sdk_event_cache_bytes":database,
        @"sdk_event_cache_files":@{@"storage_types":@[@"sqlite"], @"total_bytes":database,
            @"relative_path":@"Documents/ZYFMDB.sqlite + WAL/SHM/journal",
            @"retained_history_included":@YES, @"snapshot_atomic":@NO}};
}
+ (id)fileDescriptorCount {
    DIR *directory = opendir("/dev/fd");
    if (directory) {
        int own = dirfd(directory); NSUInteger count = 0; struct dirent *entry;
        errno = 0;
        while ((entry = readdir(directory))) {
            char *end; long fd = strtol(entry->d_name, &end, 10);
            if (end != entry->d_name && !*end && fd >= 0 && fd != own) count++;
        }
        int failure = errno; closedir(directory);
        return failure ? (id)NSNull.null : @(count);
    }
    // Bounded fallback when /dev/fd is not exposed by the sandbox. Scan the hard
    // limit: an already-open FD may be above a subsequently lowered soft limit.
    struct rlimit limit;
    if (getrlimit(RLIMIT_NOFILE, &limit) || limit.rlim_max > 65536) return NSNull.null;
    NSUInteger count = 0;
    for (int fd = 0; fd < (int)limit.rlim_max; fd++) {
        if (fcntl(fd, F_GETFD) >= 0) count++;
        else if (errno != EBADF) return NSNull.null;
    }
    return @(count);
}
+ (NSDictionary *)networkInterfaces {
    struct ifaddrs *interfaces = NULL;
    if (getifaddrs(&interfaces)) return nil;
    NSMutableDictionary *result = [NSMutableDictionary new];
    for (struct ifaddrs *item = interfaces; item; item = item->ifa_next) {
        if (!item->ifa_addr || item->ifa_addr->sa_family != AF_LINK || !item->ifa_data || !item->ifa_name) continue;
        NSString *name = @(item->ifa_name);
        // Only physical Wi-Fi/Ethernet and cellular interfaces. VPN, loopback,
        // bridge and peer-to-peer interfaces can account the same traffic twice.
        if (![name hasPrefix:@"en"] && ![name hasPrefix:@"pdp_ip"]) continue;
        struct if_data *data = item->ifa_data;
        result[name] = @{@"rx":@(data->ifi_ibytes), @"tx":@(data->ifi_obytes)};
    }
    freeifaddrs(interfaces);
    return result.count ? result : nil;
}
+ (NSDictionary *)networkRates:(NSDictionary *)current previous:(NSDictionary *)previous seconds:(double)seconds {
    NSMutableDictionary *result = [@{@"network_total_rx_bytes_per_sec":NSNull.null, @"network_total_tx_bytes_per_sec":NSNull.null} mutableCopy];
    if (!current.count || !previous.count || seconds <= 0 || !isfinite(seconds) ||
        ![[NSSet setWithArray:current.allKeys] isEqual:[NSSet setWithArray:previous.allKeys]]) return result;
    for (NSString *direction in @[@"rx", @"tx"]) {
        double delta = 0; BOOL valid = YES;
        for (NSString *name in current) {
            NSNumber *value = current[name][direction], *old = previous[name][direction];
            if (![value isKindOfClass:NSNumber.class] || ![old isKindOfClass:NSNumber.class] || value.doubleValue < old.doubleValue) { valid = NO; break; }
            delta += value.doubleValue - old.doubleValue;
        }
        if (valid) result[[NSString stringWithFormat:@"network_total_%@_bytes_per_sec", direction]] = @(delta/seconds);
    }
    return result;
}
+ (id)databaseBytesAtURL:(NSURL *)url {
    // Pinned GuanceSDK 1.6.8-alpha.9 uses Documents/ZYFMDB.sqlite. Observe
    // logical sizes only; never open SQLite or inspect SDK/user record contents.
    unsigned long long bytes = 0;
    for (NSString *suffix in @[@"", @"-wal", @"-shm", @"-journal"]) {
        struct stat info;
        if (lstat([url.path stringByAppendingString:suffix].fileSystemRepresentation, &info)) {
            if (errno == ENOENT) continue;
            return NSNull.null;
        }
        if (!S_ISREG(info.st_mode)) return NSNull.null;
        bytes += info.st_size;
    }
    return @(bytes);
}
@end
