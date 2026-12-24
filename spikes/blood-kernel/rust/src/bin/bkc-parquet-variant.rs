//! Test fixtures: rewrites one Parquet file with a chosen layout, so the Blood reader and DuckDB
//! can be compared on shapes DuckDB does not write by itself (many small pages per chunk, a
//! dictionary that falls back to PLAIN part way, empty row groups, Zstd).
//! usage: bkc-parquet-variant IN OUT none|snappy|zstd PAGE_ROWS GROUP_ROWS DICT_BYTES EMPTY_GROUPS
//! DICT_BYTES 0 turns the dictionary off.

use parquet::arrow::{ArrowWriter, arrow_reader::ParquetRecordBatchReaderBuilder};
use parquet::basic::{Compression, ZstdLevel};
use parquet::file::properties::WriterProperties;
use std::error::Error;
use std::fs::File;

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [input, out, codec, page_rows, group_rows, dict_bytes, empty] = args.as_slice() else {
        return Err("usage: bkc-parquet-variant IN OUT CODEC PAGE_ROWS GROUP_ROWS DICT_BYTES EMPTY".into());
    };
    let codec = match codec.as_str() {
        "none" => Compression::UNCOMPRESSED,
        "snappy" => Compression::SNAPPY,
        "zstd" => Compression::ZSTD(ZstdLevel::try_new(3)?),
        other => return Err(format!("unknown codec {other}").into()),
    };
    let dict: usize = dict_bytes.parse()?;
    let empty: usize = empty.parse()?;
    let page: usize = page_rows.parse()?;
    let group: usize = group_rows.parse()?;
    let props = || {
        WriterProperties::builder()
            .set_compression(codec)
            .set_data_page_row_count_limit(page)
            .set_write_batch_size(page.min(1024))
            .set_max_row_group_row_count(Some(group))
            .set_dictionary_enabled(dict > 0)
            .set_dictionary_page_size_limit(dict.max(1))
            .build()
    };
    let reader = ParquetRecordBatchReaderBuilder::try_new(File::open(input)?)?.with_batch_size(group);
    let schema = reader.schema().clone();
    let mut writer = ArrowWriter::try_new(File::create(out)?, schema, Some(props()))?;
    if empty == 0 {
        for batch in reader.build()? {
            writer.write(&batch?)?;
        }
        writer.close()?;
        return Ok(());
    }
    let (mut file, factory) = writer.into_serialized_writer()?;
    // Empty row groups, then the data as further groups copied from a normal write.
    for _ in 0..empty {
        let mut group = file.next_row_group()?;
        while let Some(column) = group.next_column()? {
            column.close()?;
        }
        group.close()?;
    }
    let mut index = empty;
    for batch in reader.build()? {
        let batch = batch?;
        let mut columns = factory.create_column_writers(index)?;
        let mut leaf = columns.iter_mut();
        for (field, array) in batch.schema().fields().iter().zip(batch.columns()) {
            for levels in parquet::arrow::arrow_writer::compute_leaves(field, array)? {
                leaf.next().ok_or("too few column writers")?.write(&levels)?;
            }
        }
        let mut group = file.next_row_group()?;
        for column in columns {
            column.close()?.append_to_row_group(&mut group)?;
        }
        group.close()?;
        index += 1;
    }
    file.close()?;
    Ok(())
}
