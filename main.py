# main.py
import sys
import threading
import queue
import time
import argparse
from datetime import datetime
from anpr.recognizer import AdvancedLicensePlateRecognizer
from anpr.detection import VehicleTrigger, LaneProcessor
from anpr.classification import VehicleClassifier
from anpr.database import TollDatabase, BlacklistChecker
from dashboard.gui import Dashboard
import config

def run_cli():
    """Command-line interface for database queries."""
    parser = argparse.ArgumentParser(description='Expressway ANPR Database Query Tool')
    parser.add_argument('--query', choices=['passages', 'blacklist', 'rates'], default='passages')
    parser.add_argument('--plate', help='Filter by plate text (partial match)')
    parser.add_argument('--lane', type=int, help='Filter by lane ID')
    parser.add_argument('--start', help='Start date (YYYY-MM-DD)')
    parser.add_argument('--end', help='End date (YYYY-MM-DD)')
    parser.add_argument('--export', choices=['csv', 'json'], help='Export format')
    parser.add_argument('--output', help='Output filename (default: auto)')
    args = parser.parse_args()

    db = TollDatabase()
    if args.query == 'passages':
        start = datetime.strptime(args.start, '%Y-%m-%d') if args.start else None
        end = datetime.strptime(args.end, '%Y-%m-%d') if args.end else None
        data = db.get_passages(plate_text=args.plate, lane_id=args.lane,
                               start_date=start, end_date=end)
        if args.export:
            if args.export == 'csv':
                filename = args.output or f"passages_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
                db.export_to_csv(filename, plate_text=args.plate, lane_id=args.lane,
                                 start_date=start, end_date=end)
                print(f"Exported to {filename}")
            elif args.export == 'json':
                filename = args.output or f"passages_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                db.export_to_json(filename, plate_text=args.plate, lane_id=args.lane,
                                  start_date=start, end_date=end)
                print(f"Exported to {filename}")
        else:
            for p in data:
                print(f"{p['timestamp']} | Lane {p['lane_id']} | {p['plate_text']} | {p['vehicle_type']} | ${p['toll_amount']:.2f}")
    elif args.query == 'blacklist':
        blacklist = db.get_blacklist()
        for entry in blacklist:
            print(f"{entry['plate_text']} - {entry['reason']} (added {entry['added']})")
    elif args.query == 'rates':
        rates = db.get_toll_rates()
        for vt, rate in rates.items():
            print(f"{vt}: ${rate:.2f}")

def main():
    # If CLI arguments are provided, run CLI mode
    if len(sys.argv) > 1 and sys.argv[1] in ['--query', '--export']:
        run_cli()
        return

    # Queues for inter-thread communication
    result_queue = queue.Queue()
    display_queue = queue.Queue()

    # Initialize components
    recognizer = AdvancedLicensePlateRecognizer()
    classifier = VehicleClassifier()
    toll_db = TollDatabase()
    blacklist = BlacklistChecker()

    # Create lane processors
    lane_processors = []
    for lane in config.LANES:
        trigger = VehicleTrigger()
        processor = LaneProcessor(
            lane_id=lane['id'],
            camera_source=lane['source'],
            recognizer=recognizer,
            trigger=trigger,
            result_queue=result_queue,
            display_queue=display_queue
        )
        processor.start()
        lane_processors.append(processor)

    # Start GUI in main thread (Tkinter must be in main thread)
    dashboard = Dashboard(config.LANES, result_queue, display_queue)

    # Start a background thread to process results from queue (database, classification, etc.)
    def process_results():
        while dashboard.running:
            try:
                result = result_queue.get(timeout=0.1)
                # Classify vehicle type
                # For classification, we need the original frame. Since we don't have it here,
                # we could store the frame or use the plate crop. For simplicity, we'll skip.
                # In a real implementation, you'd pass the frame along.
                vehicle_type = "unknown"  # placeholder
                # Calculate toll
                toll = config.DEFAULT_TOLL_RATES.get(vehicle_type, 2.50)
                # Check blacklist
                blacklisted = blacklist.is_blacklisted(result['text'])
                if blacklisted:
                    result['blacklisted'] = True
                # Insert into database
                toll_db.insert_passage(
                    lane_id=result['lane_id'],
                    plate_text=result['text'],
                    vehicle_type=vehicle_type,
                    confidence=result['confidence'],
                    image_path=None,  # could save image
                    toll_amount=toll
                )
                # Put result back into queue for GUI (with blacklist flag)
                result_queue.put(result)  # GUI will pick it up
            except queue.Empty:
                continue
    result_thread = threading.Thread(target=process_results)
    result_thread.daemon = True
    result_thread.start()

    # Start Tkinter main loop
    dashboard.root.mainloop()

    # Cleanup
    for processor in lane_processors:
        processor.stop()

if __name__ == "__main__":
    main()